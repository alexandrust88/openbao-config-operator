//go:build integration

package integration

import (
	"context"
	"testing"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	identityv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/identity/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestIntegrationIdentityRawFieldReadback(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := identitySetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/field-readback", nil)
	for _, ns := range []string{"", "field-readback"} {
		scope := "root"
		if ns != "" {
			scope = "child"
		}
		t.Run(scope, func(t *testing.T) {
			bao := e.bao.WithNamespace(ns)
			mustWrite(ctx, t, bao, "sys/auth/field-userpass", map[string]any{"type": "userpass"})
			accessor := identityAccessor(ctx, t, bao, "field-userpass")
			spec := identityRevDeleteSpec()
			spec.Namespace = ns

			t.Run("entity-alias", func(t *testing.T) {
				entityID := fieldReadbackIdentityID(ctx, t, bao, "identity/entity", map[string]any{"name": "field-entity"})
				otherID := fieldReadbackIdentityID(ctx, t, bao, "identity/entity", map[string]any{"name": "field-other-entity"})
				alias := &identityv1alpha1.IdentityEntityAlias{
					ObjectMeta: metav1.ObjectMeta{Name: "field-" + scope + "-entity-alias", Namespace: namespace},
					Spec: identityv1alpha1.IdentityEntityAliasSpec{
						ResourceSpec: spec, AliasName: "field-user", EntityID: entityID, MountAccessor: accessor,
					},
				}
				mustCreate(ctx, t, e.k8s, alias)
				waitFor(t, "raw entity alias ready", func() error { return identityExpectID(ctx, e.k8s, alias) })
				path := "identity/entity-alias/id/" + alias.Status.ID
				want := map[string]any{"canonical_id": entityID, "mount_accessor": accessor, "name": "field-user"}
				if err := identityExpectFields(ctx, bao, path, want); err != nil {
					t.Fatal(err)
				}
				mustWrite(ctx, t, bao, path, map[string]any{"canonical_id": otherID})
				waitFor(t, "raw entity ID drift repaired", func() error { return identityExpectFields(ctx, bao, path, want) })
				if err := e.k8s.Delete(ctx, alias); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "raw entity alias CR gone", func() error { return expectGone(ctx, e.k8s, alias) })
				if err := expectAbsent(ctx, bao, path); err != nil {
					t.Fatal(err)
				}
			})

			t.Run("group-alias", func(t *testing.T) {
				groupID := fieldReadbackIdentityID(ctx, t, bao, "identity/group", map[string]any{"name": "field-external", "type": "external"})
				otherID := fieldReadbackIdentityID(ctx, t, bao, "identity/group", map[string]any{"name": "field-other-external", "type": "external"})
				alias := &identityv1alpha1.IdentityGroupAlias{
					ObjectMeta: metav1.ObjectMeta{Name: "field-" + scope + "-group-alias", Namespace: namespace},
					Spec: identityv1alpha1.IdentityGroupAliasSpec{
						ResourceSpec: spec, AliasName: "field-group", GroupID: groupID, MountAccessor: accessor,
					},
				}
				mustCreate(ctx, t, e.k8s, alias)
				waitFor(t, "raw group alias ready", func() error { return identityExpectID(ctx, e.k8s, alias) })
				path := "identity/group-alias/id/" + alias.Status.ID
				want := map[string]any{"canonical_id": groupID, "mount_accessor": accessor, "name": "field-group"}
				if err := identityExpectFields(ctx, bao, path, want); err != nil {
					t.Fatal(err)
				}
				mustWrite(ctx, t, bao, path, map[string]any{"canonical_id": otherID, "name": "field-group", "mount_accessor": accessor})
				waitFor(t, "raw group ID drift repaired", func() error { return identityExpectFields(ctx, bao, path, want) })
				if err := e.k8s.Delete(ctx, alias); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "raw group alias CR gone", func() error { return expectGone(ctx, e.k8s, alias) })
				if err := expectAbsent(ctx, bao, path); err != nil {
					t.Fatal(err)
				}
			})

			t.Run("group-membership", func(t *testing.T) {
				groupID := fieldReadbackIdentityID(ctx, t, bao, "identity/group", map[string]any{"name": "field-parent", "type": "internal"})
				memberID := fieldReadbackIdentityID(ctx, t, bao, "identity/group", map[string]any{"name": "field-member", "type": "internal"})
				membership := &identityv1alpha1.IdentityGroupMembership{
					ObjectMeta: metav1.ObjectMeta{Name: "field-" + scope + "-membership", Namespace: namespace},
					Spec:       identityv1alpha1.IdentityGroupMembershipSpec{ResourceSpec: spec, GroupID: groupID, MemberGroupID: memberID},
				}
				mustCreate(ctx, t, e.k8s, membership)
				waitFor(t, "raw membership ready", func() error { return expectReady(ctx, e.k8s, membership) })
				path := "identity/group/id/" + groupID
				if err := identityExpectMemberGroups(ctx, bao, path, memberID); err != nil {
					t.Fatal(err)
				}
				mustWrite(ctx, t, bao, path, map[string]any{"member_group_ids": []string{}})
				waitFor(t, "raw membership drift repaired", func() error { return identityExpectMemberGroups(ctx, bao, path, memberID) })
				if err := e.k8s.Delete(ctx, membership); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "raw membership CR gone", func() error { return expectGone(ctx, e.k8s, membership) })
				if err := identityExpectMemberGroups(ctx, bao, path); err != nil {
					t.Fatal(err)
				}
				if err := identityExpectFields(ctx, bao, "identity/group/id/"+memberID, map[string]any{"name": "field-member"}); err != nil {
					t.Fatal(err)
				}
			})
		})
	}
}

func fieldReadbackIdentityID(ctx context.Context, t *testing.T, bao openbao.Client, path string, payload map[string]any) string {
	t.Helper()
	response, err := bao.Write(ctx, path, payload)
	if err != nil {
		t.Fatal(err)
	}
	id, _ := response["id"].(string)
	if id == "" {
		t.Fatalf("%s did not return an identity ID", path)
	}
	return id
}
