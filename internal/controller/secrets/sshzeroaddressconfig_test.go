package secrets

import (
	"errors"
	"reflect"
	"testing"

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
