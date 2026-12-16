package auth

import (
	"testing"
	"time"

	authv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/auth/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestGCPRoleNarrowing(t *testing.T) {
	role := &authv1alpha1.GCPAuthRole{ObjectMeta: cloudMeta("falcon"), Spec: authv1alpha1.GCPAuthRoleSpec{
		MountPath: "gcp/alpha", Name: "pilot", Type: cloudLitIAM,
		BoundServiceAccounts: []string{cloudSAEmail}, BoundProjects: []string{cloudLitProject},
		AddGroupAliases: new(false), AllowGCEInference: new(false), MaxJWTExp: cloudDur(5 * time.Minute),
		TokenFields: authv1alpha1.TokenFields{
			TokenBaseFields: authv1alpha1.TokenBaseFields{
				TokenNoDefaultPolicy: new(true), TokenBoundCIDRs: []string{cloudCIDR},
				TokenExplicitMaxTTL: cloudDur(time.Hour), TokenPeriod: cloudDur(10 * time.Minute),
				TokenNumUses: new(int32(1)), TokenType: authv1alpha1.TokenTypeService,
			},
			TokenPolicies: []string{authLitReader}, TokenStrictlyBindIP: new(true),
			TokenTTL: cloudDur(10 * time.Minute), TokenMaxTTL: cloudDur(30 * time.Minute),
		},
	}}
	want := engine.Payload{
		authLitType: cloudLitIAM, cloudLitBoundServiceAccounts: []string{cloudSAEmail},
		"bound_projects": []string{cloudLitProject}, "add_group_aliases": false,
		cloudKeyAllowGCEInference: false, cloudLitMaxJwtExp: 300,
		keyTokenNoDefaultPolicy: true, keyTokenBoundCIDRs: []string{cloudCIDR},
		keyTokenExplicitMaxTTL: 3600, keyTokenPeriod: 600, keyTokenNumUses: 1, keyTokenType: authLitService,
		keyTokenPolicies: []string{authLitReader}, keyTokenStrictlyBindIP: true, keyTokenTTL: 600, keyTokenMaxTTL: 1800,
	}
	for key, broader := range map[string]any{
		cloudLitBoundServiceAccounts: []string{"*"}, "bound_projects": []string{cloudLitProject, "beta"},
		"add_group_aliases": true, cloudKeyAllowGCEInference: true, cloudLitMaxJwtExp: 900,
		keyTokenNoDefaultPolicy: false, keyTokenBoundCIDRs: []string{cloudCIDR, "192.168.10.0/24"},
		keyTokenExplicitMaxTTL: 7200, keyTokenPeriod: 1200, keyTokenNumUses: 0, keyTokenType: "default",
		keyTokenPolicies: []string{authLitReader, authLitWriter}, keyTokenStrictlyBindIP: false, keyTokenTTL: 900, keyTokenMaxTTL: 3600,
	} {
		t.Run("iam/"+key, func(t *testing.T) {
			cloudCheckGolden(t, GCPAuthRoleAdapter{}, role, "auth/gcp/alpha/role/pilot", want, want, key, broader)
		})
	}

	gce := &authv1alpha1.GCPAuthRole{ObjectMeta: cloudMeta("gamma"), Spec: authv1alpha1.GCPAuthRoleSpec{
		Type: cloudLitGCE, BoundZones: []string{cloudLitEuropeWest3A}, BoundRegions: []string{cloudLitEuropeWest3},
		BoundInstanceGroups: []string{cloudInstanceGroup}, BoundLabels: map[string]string{"plane": "gamma"},
	}}
	gceWant := engine.Payload{
		authLitType: cloudLitGCE, "bound_zones": []string{cloudLitEuropeWest3A}, "bound_regions": []string{cloudLitEuropeWest3},
		"bound_instance_groups": []string{cloudInstanceGroup}, "bound_labels": []string{"plane:gamma"},
	}
	read := map[string]any{
		authLitRoleType: cloudLitGCE, "bound_zones": []string{cloudLitEuropeWest3A}, "bound_regions": []string{cloudLitEuropeWest3},
		"bound_instance_groups": []string{cloudInstanceGroup}, "bound_labels": map[string]string{"plane": "gamma"},
	}
	for key, broader := range map[string]any{
		"bound_zones": []string{cloudLitEuropeWest3A, "europe-west3-b"}, "bound_regions": []string{cloudLitEuropeWest3, "europe-west1"},
		"bound_instance_groups": []string{cloudInstanceGroup, "theta"}, "bound_labels": map[string]string{},
	} {
		t.Run("gce/"+key, func(t *testing.T) {
			cloudCheckGolden(t, GCPAuthRoleAdapter{}, gce, "auth/gcp/role/gamma", gceWant, read, key, broader)
		})
	}
}
