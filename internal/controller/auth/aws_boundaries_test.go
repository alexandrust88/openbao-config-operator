package auth

import (
	"maps"
	"slices"
	"testing"

	authv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/auth/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestAWSRoleNarrowing(t *testing.T) {
	a := AWSAuthRoleAdapter{}
	role := &authv1alpha1.AWSAuthRole{ObjectMeta: cloudMeta("resource"), Spec: authv1alpha1.AWSAuthRoleSpec{
		MountPath: "falcon-alpha", Name: "pilot", AuthType: cloudLitIAM,
		BoundIAMPrincipalARNs: []string{cloudARNRoleApp}, ResolveAWSUniqueIDs: new(true),
		TokenFields: authv1alpha1.TokenFields{
			TokenBaseFields: authv1alpha1.TokenBaseFields{
				TokenBoundCIDRs: []string{cloudCIDR}, TokenNoDefaultPolicy: new(true),
			},
			TokenPolicies: []string{authLitReader}, TokenStrictlyBindIP: new(true),
		},
	}}
	if path := a.Path(role); path != "auth/falcon-alpha/role/pilot" {
		t.Fatalf("unexpected role path %s", path)
	}
	desired, err := a.Desired(t.Context(), nil, role)
	if err != nil {
		t.Fatal(err)
	}
	read := engine.Payload{
		cloudLitAuthType: cloudLitIAM, "bound_iam_principal_arn": []any{cloudARNRoleApp}, "resolve_aws_unique_ids": true,
		keyTokenBoundCIDRs: []any{cloudCIDR}, keyTokenPolicies: []any{authLitReader},
		keyTokenStrictlyBindIP: true, keyTokenNoDefaultPolicy: true,
	}
	if diff := engine.Diff(desired, read, a.Fields()); len(diff) != 0 {
		t.Fatalf("restricted role did not converge: %v", diff)
	}
	staleFields := engine.Payload{
		cloudLitAuthType: "ec2", "bound_iam_principal_arn": []any{cloudARNRoleApp, cloudARNRoleOps},
		"resolve_aws_unique_ids": false, keyTokenBoundCIDRs: []any{cloudCIDR, "192.0.2.0/24"},
		keyTokenPolicies: []any{authLitReader, authLitWriter}, keyTokenStrictlyBindIP: false, keyTokenNoDefaultPolicy: false,
	}
	for key, stale := range staleFields {
		observed := maps.Clone(read)
		observed[key] = stale
		if diff := engine.Diff(desired, observed, a.Fields()); !slices.Equal(diff, []string{key}) {
			t.Errorf("stale %s: got diff %v", key, diff)
		}
	}
}
