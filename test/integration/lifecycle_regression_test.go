//go:build integration

package integration

import (
	"context"
	"fmt"
	"reflect"
	"strings"
	"testing"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/util/retry"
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
			entity := &identityv1alpha1.IdentityEntity{
				ObjectMeta: metav1.ObjectMeta{Name: "lifecycle-entity-" + scope, Namespace: namespace},
				Spec:       identityv1alpha1.IdentityEntitySpec{ResourceSpec: spec, Policies: []string{"default"}},
			}
			mustCreate(ctx, t, e.k8s, entity)
			waitFor(t, "entity ready", func() error { return identityExpectID(ctx, e.k8s, entity) })
			path := "identity/entity/id/" + entity.Status.ID
			if err := e.k8s.Delete(ctx, entity); err != nil {
				t.Fatal(err)
			}
			waitFor(t, "entity delete guarded", func() error {
				return expectSynced(ctx, e.k8s, entity, commonv1alpha1.ReasonDeleteGuarded, commonv1alpha1.AnnotationAllowDestructiveDelete)
			})
			if err := identityExpectPolicies(ctx, bao, path, "default"); err != nil {
				t.Fatal(err)
			}
			if err := retry.RetryOnConflict(retry.DefaultRetry, func() error {
				if err := e.k8s.Get(ctx, client.ObjectKeyFromObject(entity), entity); err != nil {
					return err
				}
				entity.Annotations = map[string]string{commonv1alpha1.AnnotationAllowDestructiveDelete: "true"}
				return e.k8s.Update(ctx, entity)
			}); err != nil {
				t.Fatal(err)
			}
			waitFor(t, "entity CR gone", func() error { return expectGone(ctx, e.k8s, entity) })
			waitFor(t, "entity removed by ID", func() error { return expectAbsent(ctx, bao, path) })
			if err := expectAbsent(ctx, bao, "identity/entity/name/"+entity.Name); err != nil {
				t.Fatal(err)
			}
		})
	}
}
