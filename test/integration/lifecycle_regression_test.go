//go:build integration

package integration

import (
	"context"
	"fmt"
	"reflect"
	"strings"
	"testing"

	"k8s.io/apimachinery/pkg/api/meta"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	identityv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/identity/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestIntegrationOrphanOnlySingletonLifecycle(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := gapsSetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/lifecycle-singletons", nil)
	for _, ns := range []string{"", "lifecycle-singletons"} {
		scope := "root"
		if ns != "" {
			scope = "child"
		}
		t.Run(scope, func(t *testing.T) {
			bao := e.bao.WithNamespace(ns)
			mustWrite(ctx, t, bao, "sys/mounts/lifecycle-transit", map[string]any{"type": "transit"})
			mustWrite(ctx, t, bao, "sys/mounts/lifecycle-pki", map[string]any{"type": "pki"})
			mustWrite(ctx, t, bao, "lifecycle-pki/keys/generate/internal", map[string]any{"key_name": "initial", "key_type": "ec"})
			mustWrite(ctx, t, bao, "lifecycle-pki/keys/generate/internal", map[string]any{"key_name": "retained", "key_type": "ec"})
			spec := secretsAdoptSpec(commonv1alpha1.DeletionPolicyOrphan)
			spec.Namespace = ns
			for _, tc := range []struct {
				name string
				path string
				obj  engine.Object
			}{
				{"transit-cache", "lifecycle-transit/cache-config", &secretsv1alpha1.TransitCacheConfig{Spec: secretsv1alpha1.TransitCacheConfigSpec{ResourceSpec: spec, MountPath: "lifecycle-transit", Size: new(int32(100))}}},
				{"transit-keys", "lifecycle-transit/config/keys", &secretsv1alpha1.TransitKeyConfig{Spec: secretsv1alpha1.TransitKeyConfigSpec{ResourceSpec: spec, MountPath: "lifecycle-transit", DisableUpsert: new(true)}}},
				{"pki-keys", "lifecycle-pki/config/keys", &secretsv1alpha1.PKIKeyConfig{Spec: secretsv1alpha1.PKIKeyConfigSpec{ResourceSpec: spec, MountPath: "lifecycle-pki", DefaultKey: "retained"}}},
			} {
				t.Run(tc.name, func(t *testing.T) {
					tc.obj.SetName("lifecycle-" + scope + "-" + tc.name)
					tc.obj.SetNamespace(namespace)
					mustCreate(ctx, t, e.k8s, tc.obj)
					waitFor(t, "singleton ready", func() error { return expectReady(ctx, e.k8s, tc.obj) })
					before, err := bao.Read(ctx, tc.path)
					if err != nil {
						t.Fatal(err)
					}
					if err := e.k8s.Delete(ctx, tc.obj); err != nil {
						t.Fatal(err)
					}
					waitFor(t, "singleton CR gone", func() error { return expectGone(ctx, e.k8s, tc.obj) })
					stayFor(t, "orphan retains singleton configuration", 3*driftInterval, func() error {
						after, err := bao.Read(ctx, tc.path)
						if err != nil {
							return err
						}
						if !reflect.DeepEqual(after, before) {
							return fmt.Errorf("singleton configuration changed after orphaning")
						}
						return nil
					})
				})
			}
		})
	}
}

func TestIntegrationIdentityGroupLifecycle(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := identitySetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/lifecycle-groups", nil)
	for _, ns := range []string{"", "lifecycle-groups"} {
		scope := "root"
		if ns != "" {
			scope = "child"
		}
		for _, policy := range []commonv1alpha1.DeletionPolicy{commonv1alpha1.DeletionPolicyOrphan, commonv1alpha1.DeletionPolicyDelete} {
			t.Run(scope+"/"+string(policy), func(t *testing.T) {
				bao := e.bao.WithNamespace(ns)
				spec := identitySpec()
				spec.Namespace, spec.DeletionPolicy = ns, policy
				group := &identityv1alpha1.IdentityGroup{
					ObjectMeta: metav1.ObjectMeta{Name: "lifecycle-group-" + scope + "-" + strings.ToLower(string(policy)), Namespace: namespace},
					Spec:       identityv1alpha1.IdentityGroupSpec{ResourceSpec: spec, Policies: []string{"default"}},
				}
				mustCreate(ctx, t, e.k8s, group)
				waitFor(t, "group ready", func() error { return identityExpectID(ctx, e.k8s, group) })
				path := "identity/group/id/" + group.Status.ID
				if err := identityExpectPolicies(ctx, bao, path, "default"); err != nil {
					t.Fatal(err)
				}
				if err := e.k8s.Delete(ctx, group); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "group CR gone", func() error { return expectGone(ctx, e.k8s, group) })
				if policy == commonv1alpha1.DeletionPolicyDelete {
					waitFor(t, "group removed by ID", func() error { return expectAbsent(ctx, bao, path) })
					if err := expectAbsent(ctx, bao, "identity/group/name/"+group.Name); err != nil {
						t.Fatal(err)
					}
				} else {
					stayFor(t, "orphan group remains", 3*driftInterval, func() error { return identityExpectPolicies(ctx, bao, path, "default") })
				}
			})
		}
	}
}

func TestIntegrationIdentityEntityGuardedDeletion(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := identitySetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/lifecycle-entities", nil)
	for _, ns := range []string{"", "lifecycle-entities"} {
		scope := "root"
		if ns != "" {
			scope = "child"
		}
		t.Run(scope, func(t *testing.T) {
			bao := e.bao.WithNamespace(ns)
			spec := identityRevDeleteSpec()
			spec.Namespace = ns
			const paused = commonv1alpha1.AnnotationPaused
			const approve = commonv1alpha1.AnnotationAllowDestructiveDelete
			entity := &identityv1alpha1.IdentityEntity{
				ObjectMeta: metav1.ObjectMeta{Name: "lifecycle-entity-" + scope, Namespace: namespace,
					Annotations: map[string]string{paused: "true", approve: "true"}},
				Spec: identityv1alpha1.IdentityEntitySpec{ResourceSpec: spec, Policies: []string{"default"}},
			}
			patch := func(change func()) {
				t.Helper()
				before := entity.DeepCopy()
				change()
				if err := e.k8s.Patch(ctx, entity, client.MergeFrom(before)); err != nil {
					t.Fatal(err)
				}
			}
			blocked := func(reason, annotation string) {
				t.Helper()
				waitFor(t, reason, func() error {
					if err := expectSynced(ctx, e.k8s, entity, reason, annotation); err != nil {
						return err
					}
					synced := meta.FindStatusCondition(entity.Status.Conditions, commonv1alpha1.ConditionSynced)
					if synced.ObservedGeneration != entity.Generation || synced.Status != metav1.ConditionFalse {
						return fmt.Errorf("expected Synced=False at generation %d, got %+v", entity.Generation, synced)
					}
					return nil
				})
			}
			mustCreate(ctx, t, e.k8s, entity)
			blocked(commonv1alpha1.ReasonPaused, paused)
			if err := expectAbsent(ctx, bao, "identity/entity/name/"+entity.Name); err != nil {
				t.Fatal(err)
			}
			patch(func() { entity.Annotations[paused] = "false" })
			waitFor(t, "entity ready", func() error { return identityExpectID(ctx, e.k8s, entity) })
			path := "identity/entity/id/" + entity.Status.ID
			patch(func() {
				entity.Annotations[paused] = "true"
				entity.Spec.Policies = []string{"reader"}
				delete(entity.Annotations, approve)
			})
			blocked(commonv1alpha1.ReasonPaused, paused)
			if err := identityExpectPolicies(ctx, bao, path, "default"); err != nil {
				t.Fatal(err)
			}
			patch(func() { delete(entity.Annotations, paused) })
			waitFor(t, "unpause applies pending policy", func() error {
				if err := expectReady(ctx, e.k8s, entity); err != nil {
					return err
				}
				if !engine.Reconciled(entity) {
					return fmt.Errorf("entity has not reconciled generation %d", entity.Generation)
				}
				return identityExpectPolicies(ctx, bao, path, "reader")
			})
			if err := e.k8s.Delete(ctx, entity); err != nil {
				t.Fatal(err)
			}
			blocked(commonv1alpha1.ReasonDeleteGuarded, approve)
			patch(func() {
				entity.Annotations = map[string]string{paused: "true", approve: "TRUE"}
			})
			blocked(commonv1alpha1.ReasonPaused, paused)
			patch(func() { delete(entity.Annotations, paused) })
			blocked(commonv1alpha1.ReasonDeleteGuarded, approve)
			if err := identityExpectPolicies(ctx, bao, path, "reader"); err != nil {
				t.Fatal(err)
			}
			patch(func() { entity.Annotations[approve] = "true" })
			waitFor(t, "entity CR gone", func() error { return expectGone(ctx, e.k8s, entity) })
			waitFor(t, "entity removed by ID", func() error { return expectAbsent(ctx, bao, path) })
			if err := expectAbsent(ctx, bao, "identity/entity/name/"+entity.Name); err != nil {
				t.Fatal(err)
			}
		})
	}
}
