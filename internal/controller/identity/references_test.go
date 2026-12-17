package identity

import (
	"reflect"
	"slices"
	"testing"

	common "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	identity "github.com/alexandrust88/openbao-config-operator/api/identity/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func checkReferences[T engine.Object](t *testing.T, adapter engine.Adapter[T], obj T, want ...string) {
	t.Helper()
	watcher, ok := adapter.(engine.ReferenceWatcher[T])
	if !ok {
		t.Errorf("%T does not watch Kubernetes references", adapter)
		return
	}
	got := engine.ReferencesIndexFunc(watcher)(obj)
	if !slices.Equal(got, want) {
		t.Errorf("%T indexed %v, want %v", adapter, got, want)
	}
	watched := make(map[string]bool)
	for _, kind := range watcher.ReferencedKinds() {
		name := reflect.TypeOf(kind).Elem().Name()
		if name == reflect.TypeOf(obj).Elem().Name() || watched[name] {
			t.Errorf("%T unexpected watch on %s", adapter, name)
		}
		watched[name] = true
	}
	for _, ref := range watcher.References(obj) {
		if !watched[ref.Kind] {
			t.Errorf("%T missing watch on %s", adapter, ref.Kind)
		}
	}
}

func TestIdentityReferenceIndexes(t *testing.T) {
	named := &common.LocalObjectReference{Name: "falcon"}
	selector := &common.LabelSelector{MatchLabels: map[string]string{"team": "alpha"}}
	checkReferences(t, IdentityEntityAliasAdapter{}, &identity.IdentityEntityAlias{Spec: identity.IdentityEntityAliasSpec{
		MountRef: named, EntitySelector: selector,
	}}, "AuthMount/falcon", "IdentityEntity/*")
	checkReferences(t, IdentityGroupAliasAdapter{}, &identity.IdentityGroupAlias{Spec: identity.IdentityGroupAliasSpec{
		MountSelector: selector, GroupRef: named,
	}}, "AuthMount/*", "IdentityGroup/falcon")
	checkReferences(t, IdentityGroupMembershipAdapter{}, &identity.IdentityGroupMembership{Spec: identity.IdentityGroupMembershipSpec{
		GroupRef: named, EntityRef: named,
	}}, "IdentityGroup/falcon", "IdentityEntity/falcon")
	checkReferences(t, IdentityGroupMembershipAdapter{}, &identity.IdentityGroupMembership{Spec: identity.IdentityGroupMembershipSpec{
		GroupSelector: selector, MemberGroupRef: named,
	}}, "IdentityGroup/*", "IdentityGroup/falcon")
	checkReferences(t, MFALoginEnforcementAdapter{}, &identity.MFALoginEnforcement{Spec: identity.MFALoginEnforcementSpec{
		MFAMethods: []identity.MFAMethodMatch{{MethodRef: named}},
		AuthMounts: []identity.AuthMountMatch{{MountSelector: selector}, {MountPath: "ldap"}},
		Entities:   []identity.EntityMatch{{EntityRef: named}},
		Groups:     []identity.GroupMatch{{GroupSelector: selector}},
	}}, "MFAMethod/falcon", "AuthMount/*", "IdentityEntity/falcon", "IdentityGroup/*")
	checkReferences(t, OIDCAssignmentAdapter{}, &identity.OIDCAssignment{Spec: identity.OIDCAssignmentSpec{
		Entities: []identity.EntityMatch{{EntityID: "literal"}, {EntitySelector: selector}},
		Groups:   []identity.GroupMatch{{GroupName: "external"}, {GroupRef: named}},
	}}, "IdentityEntity/*", "IdentityGroup/falcon")
	checkReferences(t, OIDCProviderAdapter{}, &identity.OIDCProvider{Spec: identity.OIDCProviderSpec{
		AllowedClients: []identity.OIDCClientMatch{{ClientRef: named}, {ClientSelector: selector}},
	}}, "OIDCClient/falcon", "OIDCClient/*")
}
