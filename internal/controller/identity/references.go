package identity

import (
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	identityv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/identity/v1alpha1"
	sysv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/sys/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/refs"
)

func watchMatches(out []engine.ObjectReference, target refs.Target, matches ...refs.Ref) []engine.ObjectReference {
	for _, match := range matches {
		if ref, ok := match.Watch(target); ok {
			out = append(out, ref)
		}
	}
	return out
}

func localRef(ref *commonv1alpha1.LocalObjectReference, sel *commonv1alpha1.LabelSelector) refs.Ref {
	return refs.Ref{ObjectName: objectRefName(ref), MatchLabels: selectorLabels(sel)}
}

func (IdentityEntityAliasAdapter) ReferencedKinds() []client.Object {
	return []client.Object{&sysv1alpha1.AuthMount{}, &identityv1alpha1.IdentityEntity{}}
}

func (IdentityEntityAliasAdapter) References(a *identityv1alpha1.IdentityEntityAlias) []engine.ObjectReference {
	out := watchMatches(nil, refs.AuthMount, entityAliasMount(a))
	return watchMatches(out, refs.Entity, localRef(a.Spec.EntityRef, a.Spec.EntitySelector))
}

func (IdentityGroupAliasAdapter) ReferencedKinds() []client.Object {
	return []client.Object{&sysv1alpha1.AuthMount{}, &identityv1alpha1.IdentityGroup{}}
}

func (IdentityGroupAliasAdapter) References(a *identityv1alpha1.IdentityGroupAlias) []engine.ObjectReference {
	out := watchMatches(nil, refs.AuthMount, groupAliasMount(a))
	return watchMatches(out, refs.Group, localRef(a.Spec.GroupRef, a.Spec.GroupSelector))
}

func (IdentityGroupMembershipAdapter) ReferencedKinds() []client.Object {
	return []client.Object{&identityv1alpha1.IdentityGroup{}, &identityv1alpha1.IdentityEntity{}}
}

func (IdentityGroupMembershipAdapter) References(m *identityv1alpha1.IdentityGroupMembership) []engine.ObjectReference {
	s := m.Spec
	out := watchMatches(nil, refs.Group, localRef(s.GroupRef, s.GroupSelector))
	out = watchMatches(out, refs.Entity, localRef(s.EntityRef, s.EntitySelector))
	return watchMatches(out, refs.Group, localRef(s.MemberGroupRef, s.MemberGroupSelector))
}

func (MFALoginEnforcementAdapter) ReferencedKinds() []client.Object {
	return []client.Object{&identityv1alpha1.MFAMethod{}, &sysv1alpha1.AuthMount{}, &identityv1alpha1.IdentityEntity{}, &identityv1alpha1.IdentityGroup{}}
}

func (MFALoginEnforcementAdapter) References(e *identityv1alpha1.MFALoginEnforcement) []engine.ObjectReference {
	out := watchMatches(nil, mfaMethodTarget, mfaMethodMatchRefs(e.Spec.MFAMethods)...)
	out = watchMatches(out, refs.AuthMount, authMountMatchRefs(e.Spec.AuthMounts)...)
	out = watchMatches(out, refs.Entity, entityMatchRefs(e.Spec.Entities)...)
	return watchMatches(out, refs.Group, groupMatchRefs(e.Spec.Groups)...)
}

func (OIDCAssignmentAdapter) ReferencedKinds() []client.Object {
	return []client.Object{&identityv1alpha1.IdentityEntity{}, &identityv1alpha1.IdentityGroup{}}
}

func (OIDCAssignmentAdapter) References(a *identityv1alpha1.OIDCAssignment) []engine.ObjectReference {
	out := watchMatches(nil, refs.Entity, entityMatchRefs(a.Spec.Entities)...)
	return watchMatches(out, refs.Group, groupMatchRefs(a.Spec.Groups)...)
}

func (OIDCProviderAdapter) ReferencedKinds() []client.Object {
	return []client.Object{&identityv1alpha1.OIDCClient{}}
}

func (OIDCProviderAdapter) References(p *identityv1alpha1.OIDCProvider) []engine.ObjectReference {
	return watchMatches(nil, oidcClientTarget, oidcClientMatchRefs(p.Spec.AllowedClients)...)
}
