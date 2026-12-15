package secrets

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"

	ctrl "sigs.k8s.io/controller-runtime"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

// +kubebuilder:rbac:groups=secrets.obco.dev,resources=sshzeroaddressconfigs,verbs=get;list;watch;update;patch
// +kubebuilder:rbac:groups=secrets.obco.dev,resources=sshzeroaddressconfigs/status,verbs=get;update;patch
// +kubebuilder:rbac:groups=secrets.obco.dev,resources=sshzeroaddressconfigs/finalizers,verbs=update

// SetupSSHZeroAddressConfig registers the SSHZeroAddressConfig controller with the manager.
func SetupSSHZeroAddressConfig(mgr ctrl.Manager, conns engine.Connections, opts engine.Options) error {
	r := engine.New[*secretsv1alpha1.SSHZeroAddressConfig](
		mgr.GetClient(),
		mgr.GetScheme(),
		mgr.GetEventRecorder("sshzeroaddressconfig-controller"),
		conns,
		SSHZeroAddressConfigAdapter{},
		func() *secretsv1alpha1.SSHZeroAddressConfig { return &secretsv1alpha1.SSHZeroAddressConfig{} },
		opts,
	)
	return r.SetupWithManager(mgr)
}

// SSHZeroAddressConfigAdapter manages the roles permitted to bypass SSH CIDR restrictions.
type SSHZeroAddressConfigAdapter struct{}

var (
	_ engine.DriftTier                                           = SSHZeroAddressConfigAdapter{}
	_ engine.Observer[*secretsv1alpha1.SSHZeroAddressConfig]     = SSHZeroAddressConfigAdapter{}
	_ engine.Writer[*secretsv1alpha1.SSHZeroAddressConfig]       = SSHZeroAddressConfigAdapter{}
	_ engine.StatusWriter[*secretsv1alpha1.SSHZeroAddressConfig] = SSHZeroAddressConfigAdapter{}
	_ engine.Adapter[*secretsv1alpha1.SSHZeroAddressConfig]      = SSHZeroAddressConfigAdapter{}
)

// Path implements engine.Adapter.
func (SSHZeroAddressConfigAdapter) Path(c *secretsv1alpha1.SSHZeroAddressConfig) string {
	return c.Spec.MountPath + "/config/zeroaddress"
}

// Desired implements engine.Adapter.
func (SSHZeroAddressConfigAdapter) Desired(_ context.Context, _ engine.Resolver, c *secretsv1alpha1.SSHZeroAddressConfig) (engine.Payload, error) {
	return engine.Payload{"roles": c.Spec.Roles}, nil
}

// Fields implements engine.Adapter.
func (SSHZeroAddressConfigAdapter) Fields() engine.FieldSpec {
	return engine.FieldSpec{Sets: []string{"roles"}}
}

// DriftTier implements engine.DriftTier for the SSH access-control override.
func (SSHZeroAddressConfigAdapter) DriftTier() engine.Tier { return engine.TierAccessCritical }

// Observe implements engine.Observer. OpenBao keeps an empty list after the last listed role is deleted; it grants
// nothing, so it counts as absent and creationPolicy Create can still take the path. Once acquired it stays present,
// otherwise an Adopt resource would stall on NotFound instead of reporting the removed roles.
func (a SSHZeroAddressConfigAdapter) Observe(ctx context.Context, c openbao.Client, obj *secretsv1alpha1.SSHZeroAddressConfig) (engine.Payload, bool, error) {
	currentGrant := obj.Status.Acquired != "" && obj.DeletionTimestamp.IsZero() && obj.Spec.ManagementPolicy != commonv1alpha1.ManagementPolicyObserve &&
		obj.Status.GrantedGeneration != 0 && obj.Status.GrantedGeneration == obj.Generation
	observed, err := c.Read(ctx, a.Path(obj))
	if errors.Is(err, openbao.ErrNotFound) && !errors.Is(err, openbao.ErrNamespaceNotFound) {
		if currentGrant && obj.Spec.CreationPolicy != commonv1alpha1.CreationPolicyAdopt {
			return nil, false, a.removedRolesError(obj, obj.Spec.Roles)
		}
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	listed := pkiStrings(observed["roles"])
	if len(listed) == 0 && obj.Status.Acquired == "" {
		return nil, false, nil
	}
	// Stall before the engine charges its write budget unless foreign roles still need removal.
	if currentGrant {
		for _, role := range listed {
			if !slices.Contains(obj.Spec.Roles, role) {
				return observed, true, nil
			}
		}
		removed := slices.DeleteFunc(slices.Clone(obj.Spec.Roles), func(role string) bool { return slices.Contains(listed, role) })
		if len(removed) > 0 {
			return nil, false, a.removedRolesError(obj, removed)
		}
	}
	return observed, true, nil
}

// WriteStatus implements engine.StatusWriter: it records the generation once all its roles are on the list.
func (a SSHZeroAddressConfigAdapter) WriteStatus(_ context.Context, _ openbao.Client, obj *secretsv1alpha1.SSHZeroAddressConfig, observed engine.Payload) error {
	if obj.Spec.ManagementPolicy == commonv1alpha1.ManagementPolicyObserve {
		return nil
	}
	if len(engine.Diff(engine.Payload{"roles": obj.Spec.Roles}, observed, a.Fields())) == 0 {
		obj.Status.GrantedGeneration = obj.Generation
	}
	return nil
}

// Write reports a missing SSH role as a prerequisite, so the engine retries without error backoff. A role that left
// the list after this generation was granted is not added again: OpenBao drops a deleted role from the list, and a
// role recreated under the same name must not inherit the address bypass.
func (a SSHZeroAddressConfigAdapter) Write(ctx context.Context, c openbao.Client, obj *secretsv1alpha1.SSHZeroAddressConfig, desired engine.Payload, _ bool) (engine.Payload, error) {
	if obj.Status.GrantedGeneration != 0 && obj.Status.GrantedGeneration == obj.Generation {
		observed, _, err := a.Observe(ctx, c, obj)
		if err != nil {
			return nil, err
		}
		listed := pkiStrings(observed["roles"])
		kept := slices.DeleteFunc(slices.Clone(obj.Spec.Roles), func(role string) bool { return !slices.Contains(listed, role) })
		if len(kept) < len(obj.Spec.Roles) {
			return nil, a.withoutRemovedRoles(ctx, c, obj, kept, listed)
		}
	}
	observed, err := c.Write(ctx, a.Path(obj), desired)
	if err == nil {
		// OpenBao accepted the full grant even if the following readback fails.
		obj.Status.GrantedGeneration = obj.Generation
	}
	var response *openbao.ResponseError
	if errors.As(err, &response) && response.StatusCode == 400 && strings.Contains(err.Error(), "does not exist") && strings.Contains(err.Error(), "Role ") {
		return nil, fmt.Errorf("SSH role prerequisite: %w: %w", engine.ErrReferenceNotReady, err)
	}
	return observed, err
}

// withoutRemovedRoles still drops roles that are not in the spec (OpenBao rejects an empty list, so the last one goes
// by deleting the list), then reports the spec roles missing from the list.
func (a SSHZeroAddressConfigAdapter) withoutRemovedRoles(ctx context.Context, c openbao.Client, obj *secretsv1alpha1.SSHZeroAddressConfig, kept, listed []string) error {
	var err error
	switch {
	case len(kept) == 0 && len(listed) > 0:
		err = c.Delete(ctx, a.Path(obj))
	case len(kept) > 0 && len(kept) < len(listed):
		_, err = c.Write(ctx, a.Path(obj), engine.Payload{"roles": kept})
	}
	if err != nil {
		return err
	}
	removed := slices.DeleteFunc(slices.Clone(obj.Spec.Roles), func(role string) bool { return slices.Contains(kept, role) })
	return a.removedRolesError(obj, removed)
}

func (a SSHZeroAddressConfigAdapter) removedRolesError(obj *secretsv1alpha1.SSHZeroAddressConfig, removed []string) error {
	return fmt.Errorf("SSH roles %q left %s after they were granted and are added again only after a spec change: %w",
		removed, a.Path(obj), engine.ErrReferenceNotReady)
}
