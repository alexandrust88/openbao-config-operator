package secrets

import (
	"context"
	"errors"
	"fmt"
	"strings"

	ctrl "sigs.k8s.io/controller-runtime"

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
	_ engine.DriftTier                                      = SSHZeroAddressConfigAdapter{}
	_ engine.Writer[*secretsv1alpha1.SSHZeroAddressConfig]  = SSHZeroAddressConfigAdapter{}
	_ engine.Adapter[*secretsv1alpha1.SSHZeroAddressConfig] = SSHZeroAddressConfigAdapter{}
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

// Write reports a missing SSH role as a prerequisite, so the engine retries without error backoff.
func (a SSHZeroAddressConfigAdapter) Write(ctx context.Context, c openbao.Client, obj *secretsv1alpha1.SSHZeroAddressConfig, desired engine.Payload, _ bool) (engine.Payload, error) {
	observed, err := c.Write(ctx, a.Path(obj), desired)
	var response *openbao.ResponseError
	if errors.As(err, &response) && response.StatusCode == 400 && strings.Contains(err.Error(), "does not exist") && strings.Contains(err.Error(), "Role ") {
		return nil, fmt.Errorf("SSH role prerequisite: %w: %w", engine.ErrReferenceNotReady, err)
	}
	return observed, err
}
