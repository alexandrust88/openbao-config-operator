package secrets

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"testing"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestSSHZeroAddressConfig(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "team/ssh", AllowAnyAddress: true, Roles: []string{"operator", "emergency"}}}
	if a.Path(obj) != "team/ssh/config/zeroaddress" {
		t.Fatal("incorrect remote path")
	}
	desired, err := a.Desired(t.Context(), nil, obj)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(desired, engine.Payload{"roles": []string{"operator", "emergency"}}) {
		t.Fatal("incorrect remote payload")
	}
	for _, tt := range []struct {
		name  string
		roles []any
		drift bool
	}{
		{"reordered", []any{"emergency", "operator"}, false},
		{"removed role", []any{"operator"}, true},
		{"added role", []any{"operator", "emergency", "unexpected"}, true},
	} {
		t.Run(tt.name, func(t *testing.T) {
			diff := engine.Diff(desired, engine.Payload{"roles": tt.roles}, a.Fields())
			if (len(diff) != 0) != tt.drift {
				t.Fatalf("unexpected differing fields: %v", diff)
			}
		})
	}
}

func TestSSHZeroAddressConfigMissingRole(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator"}}}
	for _, tc := range []struct {
		name         string
		code         int
		message      string
		prerequisite bool
	}{
		{"missing role", 400, `Role "operator" does not exist`, true},
		{"invalid config", 400, "invalid roles", false},
		{"forbidden", 403, `Role "operator" does not exist`, false},
		{"unavailable", 503, "unavailable", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cause := &openbao.ResponseError{StatusCode: tc.code, Errors: []string{tc.message}}
			_, err := a.Write(t.Context(), &cloudFakeClient{writeErr: cause}, obj, engine.Payload{"roles": obj.Spec.Roles}, false)
			if errors.Is(err, engine.ErrReferenceNotReady) != tc.prerequisite {
				t.Fatalf("unexpected prerequisite classification: %v", err)
			}
			if !errors.Is(err, cause) {
				t.Fatalf("lost original error: %v", err)
			}
		})
	}
}

func TestSSHZeroAddressConfigObserve(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator"}}}
	for _, tc := range []struct {
		name  string
		reads map[string]map[string]any
		found bool
	}{
		{"absent", nil, false},
		{"empty list after the last role was deleted", map[string]map[string]any{"ssh/config/zeroaddress": {"roles": []any{}}}, false},
		{"listed", map[string]map[string]any{"ssh/config/zeroaddress": {"roles": []any{"operator"}}}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, found, err := a.Observe(t.Context(), &cloudFakeClient{reads: tc.reads}, obj); err != nil || found != tc.found {
				t.Fatalf("found=%v err=%v, want found=%v", found, err, tc.found)
			}
		})
	}
	acquired := obj.DeepCopy()
	acquired.Status.Acquired = commonv1alpha1.AcquiredAdopted
	empty := map[string]map[string]any{"ssh/config/zeroaddress": {"roles": []any{}}}
	if _, found, err := a.Observe(t.Context(), &cloudFakeClient{reads: empty}, acquired); err != nil || !found {
		t.Fatalf("acquired empty list reported absent (Adopt would stall before Write): found=%v err=%v", found, err)
	}
	missingNamespace := errors.Join(openbao.ErrNotFound, openbao.ErrNamespaceNotFound)
	if _, _, err := a.Observe(t.Context(), &cloudFakeClient{readErr: missingNamespace}, obj); !errors.Is(err, openbao.ErrNamespaceNotFound) {
		t.Fatalf("missing namespace treated as an absent list: %v", err)
	}
}

func TestSSHZeroAddressConfigGrantedGeneration(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator", "emergency"}}}
	obj.Generation = 3
	partial := engine.Payload{"roles": []any{"operator"}}
	if err := a.WriteStatus(t.Context(), nil, obj, partial); err != nil || obj.Status.GrantedGeneration != 0 {
		t.Fatalf("partial list recorded as granted: %d %v", obj.Status.GrantedGeneration, err)
	}
	complete := engine.Payload{"roles": []any{"emergency", "operator"}}
	obj.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyObserve
	if err := a.WriteStatus(t.Context(), nil, obj, complete); err != nil || obj.Status.GrantedGeneration != 0 {
		t.Fatalf("observing recorded a grant: %d %v", obj.Status.GrantedGeneration, err)
	}
	obj.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyManage
	if err := a.WriteStatus(t.Context(), nil, obj, complete); err != nil || obj.Status.GrantedGeneration != 3 {
		t.Fatalf("granted generation = %d %v, want 3", obj.Status.GrantedGeneration, err)
	}
}

func TestSSHZeroAddressConfigRemovedRoleNotRegranted(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	const path = "ssh/config/zeroaddress"
	newObj := func() *secretsv1alpha1.SSHZeroAddressConfig {
		obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator", "emergency"}}}
		obj.Generation, obj.Status.GrantedGeneration = 2, 2
		return obj
	}
	desired := engine.Payload{"roles": []string{"operator", "emergency"}}
	for _, tc := range []struct {
		name    string
		listed  []any
		writes  []any
		deleted bool
	}{
		{"deleted role", []any{"operator"}, nil, false},
		{"deleted role and a foreign role", []any{"operator", "intruder"}, []any{"operator"}, false},
		{"every role deleted", []any{}, nil, false},
		{"every role deleted and a foreign role", []any{"intruder"}, nil, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			bao := &sshZeroAddressFake{cloudFakeClient: &cloudFakeClient{reads: map[string]map[string]any{path: {"roles": tc.listed}}}}
			_, err := a.Write(t.Context(), bao, newObj(), desired, false)
			if !errors.Is(err, engine.ErrReferenceNotReady) || !strings.Contains(err.Error(), `"emergency"`) {
				t.Fatalf("removed role not reported: %v", err)
			}
			if tc.writes == nil && len(bao.writes) != 0 || tc.writes != nil && (len(bao.writes) != 1 || fmt.Sprint(bao.writes[0].data["roles"]) != fmt.Sprint(tc.writes)) {
				t.Fatalf("writes = %+v, want roles %v", bao.writes, tc.writes)
			}
			if (len(bao.deleted) == 1 && bao.deleted[0] == path) != tc.deleted || len(bao.deleted) > 1 {
				t.Fatalf("deletes = %v, want deleted=%v", bao.deleted, tc.deleted)
			}
		})
	}
	t.Run("spec changed", func(t *testing.T) {
		obj := newObj()
		obj.Generation = 3
		bao := &cloudFakeClient{reads: map[string]map[string]any{path: {"roles": []any{"operator"}}}}
		if _, err := a.Write(t.Context(), bao, obj, desired, false); err != nil || len(bao.writes) != 1 || !reflect.DeepEqual(bao.writes[0].data, desired) {
			t.Fatalf("new generation not written in full: %+v %v", bao.writes, err)
		}
	})
}

type sshZeroAddressFake struct {
	*cloudFakeClient
	deleted []string
}

func (f *sshZeroAddressFake) Delete(_ context.Context, path string) error {
	f.deleted = append(f.deleted, path)
	return nil
}

func TestSSHZeroAddressConfigObserveRemovedRolesBeforeWrite(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	for _, tc := range []struct {
		name    string
		listed  []any
		change  func(*secretsv1alpha1.SSHZeroAddressConfig)
		blocked bool
	}{
		{"partial removal", []any{"operator"}, nil, true},
		{"all removed", []any{}, nil, true},
		{"foreign role must still be removed", []any{"operator", "intruder"}, nil, false},
		{"complete", []any{"operator", "emergency"}, nil, false},
		{"new generation", []any{"operator"}, func(o *secretsv1alpha1.SSHZeroAddressConfig) { o.Generation++ }, false},
		{"first acquisition", []any{"operator"}, func(o *secretsv1alpha1.SSHZeroAddressConfig) { o.Status.Acquired = "" }, false},
		{"observe only", []any{"operator"}, func(o *secretsv1alpha1.SSHZeroAddressConfig) {
			o.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyObserve
		}, false},
		{"deleting", []any{"operator"}, func(o *secretsv1alpha1.SSHZeroAddressConfig) { stamp := metav1.Now(); o.DeletionTimestamp = &stamp }, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator", "emergency"}}}
			obj.Generation, obj.Status.GrantedGeneration = 2, 2
			obj.Status.Acquired = commonv1alpha1.AcquiredAdopted
			if tc.change != nil {
				tc.change(obj)
			}
			bao := &cloudFakeClient{reads: map[string]map[string]any{"ssh/config/zeroaddress": {"roles": tc.listed}}}
			_, found, err := a.Observe(t.Context(), bao, obj)
			if errors.Is(err, engine.ErrReferenceNotReady) != tc.blocked {
				t.Fatalf("blocked=%v, error=%v", tc.blocked, err)
			}
			if !tc.blocked && (!found || err != nil) {
				t.Fatalf("observation blocked required processing: found=%v err=%v", found, err)
			}
			if len(bao.writes) != 0 {
				t.Fatal("observation wrote OpenBao")
			}
		})
	}
}

func TestSSHZeroAddressConfigDeletedList(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator"}}}
	obj.Generation, obj.Status.GrantedGeneration = 2, 2
	obj.Status.Acquired = commonv1alpha1.AcquiredCreated
	bao := &cloudFakeClient{}
	if _, found, err := a.Observe(t.Context(), bao, obj); found || !errors.Is(err, engine.ErrReferenceNotReady) {
		t.Fatalf("deleted grant: found=%v err=%v", found, err)
	}
	obj.Spec.CreationPolicy = commonv1alpha1.CreationPolicyAdopt
	obj.Status.Acquired = commonv1alpha1.AcquiredAdopted
	if _, found, err := a.Observe(t.Context(), bao, obj); found || err != nil {
		t.Fatalf("deleted adopted list: found=%v err=%v", found, err)
	}
	obj.Spec.CreationPolicy = commonv1alpha1.CreationPolicyCreateOrAdopt
	obj.Generation++
	if _, found, err := a.Observe(t.Context(), bao, obj); found || err != nil {
		t.Fatalf("new generation: found=%v err=%v", found, err)
	}
}

func TestSSHZeroAddressConfigAcknowledgedGrantSurvivesFailedReadback(t *testing.T) {
	a := SSHZeroAddressConfigAdapter{}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{Spec: secretsv1alpha1.SSHZeroAddressConfigSpec{MountPath: "ssh", Roles: []string{"operator"}}}
	obj.Generation, obj.Status.GrantedGeneration = 2, 1
	desired := engine.Payload{"roles": obj.Spec.Roles}
	bao := &cloudFakeClient{writeErr: context.DeadlineExceeded}
	if _, err := a.Write(t.Context(), bao, obj, desired, false); err == nil || obj.Status.GrantedGeneration != 1 {
		t.Fatalf("failed write: generation=%d err=%v", obj.Status.GrantedGeneration, err)
	}
	bao.writeErr = nil
	if _, err := a.Write(t.Context(), bao, obj, desired, false); err != nil {
		t.Fatal(err)
	}
	obj.Status.Acquired = commonv1alpha1.AcquiredCreated
	bao.readErr = context.DeadlineExceeded
	if _, _, err := a.Observe(t.Context(), bao, obj); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("failed readback: %v", err)
	}
	bao.readErr = nil
	bao.reads = map[string]map[string]any{a.Path(obj): {"roles": []any{}}}
	if _, _, err := a.Observe(t.Context(), bao, obj); !errors.Is(err, engine.ErrReferenceNotReady) {
		t.Fatalf("removed role after failed readback: generation=%d err=%v", obj.Status.GrantedGeneration, err)
	}
}
