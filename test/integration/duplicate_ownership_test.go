//go:build integration

package integration

import (
	"context"
	"encoding/json"
	"fmt"
	"testing"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/meta"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	corev1alpha1 "github.com/alexandrust88/openbao-config-operator/api/core/v1alpha1"
	sysv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/sys/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestIntegrationDuplicateOwnership(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := setup(ctx, t)
	mustCreate(ctx, t, e.k8s, &corev1.Namespace{ObjectMeta: metav1.ObjectMeta{Name: "duplicate-contenders"}})
	mustWrite(ctx, t, e.bao, "sys/namespaces/duplicate-child", nil)
	const (
		ownerText     = "path \"secret/data/owned\" { capabilities = [\"read\"] }"
		contenderText = "path \"secret/data/owned\" { capabilities = [\"create\", \"read\"] }"
	)
	t.Run("same path in independent OpenBao namespaces", func(t *testing.T) {
		const remoteName = "namespace-isolated-owner"
		policies := make([]*sysv1alpha1.ACLPolicy, 0, 2)
		for i, remoteNamespace := range []string{"", "duplicate-child"} {
			text := ownerText
			if i == 1 {
				text = contenderText
			}
			policy := &sysv1alpha1.ACLPolicy{
				ObjectMeta: metav1.ObjectMeta{Name: fmt.Sprintf("isolated-owner-%d", i), Namespace: namespace},
				Spec: sysv1alpha1.ACLPolicySpec{
					ResourceSpec: commonv1alpha1.ResourceSpec{ConnectionRef: commonv1alpha1.ConnectionReference{Name: "dev"}, Namespace: remoteNamespace, DeletionPolicy: commonv1alpha1.DeletionPolicyDelete},
					Name:         remoteName, Policy: text,
				},
			}
			mustCreate(ctx, t, e.k8s, policy)
			policies = append(policies, policy)
		}
		for _, policy := range policies {
			waitFor(t, "independent namespace owner ready", func() error {
				if err := expectReady(ctx, e.k8s, policy); err != nil {
					return err
				}
				return expectPolicy(ctx, e.bao.WithNamespace(policy.Spec.Namespace), "sys/policies/acl/"+remoteName, policy.Spec.Policy)
			})
		}
		if err := e.k8s.Delete(ctx, policies[0]); err != nil {
			t.Fatal(err)
		}
		waitFor(t, "root owner deleted", func() error { return expectGone(ctx, e.k8s, policies[0]) })
		if err := expectAbsent(ctx, e.bao, "sys/policies/acl/"+remoteName); err != nil {
			t.Fatal(err)
		}
		if err := expectPolicy(ctx, e.bao.WithNamespace("duplicate-child"), "sys/policies/acl/"+remoteName, contenderText); err != nil {
			t.Fatalf("root deletion affected child policy: %v", err)
		}
		if err := e.k8s.Delete(ctx, policies[1]); err != nil {
			t.Fatal(err)
		}
		waitFor(t, "child owner deleted", func() error { return expectGone(ctx, e.k8s, policies[1]) })
	})
	for _, remoteNamespace := range []string{"", "duplicate-child"} {
		scope := "root"
		if remoteNamespace != "" {
			scope = "child"
		}
		for _, crossKind := range []bool{false, true} {
			kind := "policy"
			if crossKind {
				kind = "endpoint"
			}
			t.Run(scope+"/"+kind, func(t *testing.T) {
				name := "duplicate-" + scope + "-" + kind
				path := "sys/policies/acl/" + name
				bao := e.bao.WithNamespace(remoteNamespace)
				spec := commonv1alpha1.ResourceSpec{ConnectionRef: commonv1alpha1.ConnectionReference{Name: "dev"}, Namespace: remoteNamespace, DeletionPolicy: commonv1alpha1.DeletionPolicyDelete}
				owner := &sysv1alpha1.ACLPolicy{ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: namespace}, Spec: sysv1alpha1.ACLPolicySpec{ResourceSpec: spec, Name: name, Policy: ownerText}}
				mustCreate(ctx, t, e.k8s, owner)
				waitFor(t, "owner ready", func() error { return expectReady(ctx, e.k8s, owner) })
				contender := func(suffix string) engine.Object {
					candidateSpec := spec
					candidateSpec.ConnectionRef.Name = "same-server-alias"
					candidateSpec.CreationPolicy = commonv1alpha1.CreationPolicyCreateOrAdopt
					metadata := metav1.ObjectMeta{Name: name + suffix, Namespace: "duplicate-contenders"}
					if !crossKind {
						return &sysv1alpha1.ACLPolicy{ObjectMeta: metadata, Spec: sysv1alpha1.ACLPolicySpec{ResourceSpec: candidateSpec, Name: name, Policy: contenderText}}
					}
					payload, err := json.Marshal(map[string]string{"policy": contenderText})
					if err != nil {
						t.Fatal(err)
					}
					metadata.Annotations = map[string]string{commonv1alpha1.AnnotationAllowDestructiveDelete: "true"}
					return &corev1alpha1.BaoEndpoint{ObjectMeta: metadata, Spec: corev1alpha1.BaoEndpointSpec{ResourceSpec: candidateSpec, Path: path, Data: &runtime.RawExtension{Raw: payload}}}
				}
				loser := contender("-loser")
				mustCreate(ctx, t, e.k8s, loser)
				waitFor(t, "duplicate conflicts across Kubernetes namespaces and connection aliases", func() error { return expectDuplicateConflict(ctx, e.k8s, loser) })
				stayFor(t, "duplicate cannot overwrite its owner", 3*driftInterval, func() error {
					if err := expectDuplicateConflict(ctx, e.k8s, loser); err != nil {
						return err
					}
					return expectPolicy(ctx, bao, path, ownerText)
				})
				if err := e.k8s.Delete(ctx, loser); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "unacquired duplicate finalises", func() error { return expectGone(ctx, e.k8s, loser) })
				if err := expectPolicy(ctx, bao, path, ownerText); err != nil {
					t.Fatalf("deleting duplicate changed owner: %v", err)
				}
				successor := contender("-successor")
				mustCreate(ctx, t, e.k8s, successor)
				waitFor(t, "successor initially conflicts", func() error { return expectDuplicateConflict(ctx, e.k8s, successor) })
				if err := e.k8s.Delete(ctx, owner); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "owner finalises", func() error { return expectGone(ctx, e.k8s, owner) })
				waitFor(t, "successor acquires released path", func() error {
					if err := expectReady(ctx, e.k8s, successor); err != nil {
						return err
					}
					if !engine.Reconciled(successor) {
						return fmt.Errorf("successor generation not reconciled")
					}
					return expectPolicy(ctx, bao, path, contenderText)
				})
				if err := e.k8s.Delete(ctx, successor); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "successor deletes its own resource", func() error { return expectAbsent(ctx, bao, path) })
				waitFor(t, "successor finalises", func() error { return expectGone(ctx, e.k8s, successor) })
			})
		}
	}
}

func expectDuplicateConflict(ctx context.Context, k8s client.Client, obj engine.Object) error {
	if err := k8s.Get(ctx, client.ObjectKeyFromObject(obj), obj); err != nil {
		return err
	}
	status := obj.GetResourceStatus()
	for _, conditionType := range []string{commonv1alpha1.ConditionReady, commonv1alpha1.ConditionSynced} {
		condition := meta.FindStatusCondition(status.Conditions, conditionType)
		if condition == nil || condition.Status != metav1.ConditionFalse || condition.Reason != commonv1alpha1.ReasonConflict || condition.ObservedGeneration != obj.GetGeneration() {
			return fmt.Errorf("%s has not reported current Conflict", conditionType)
		}
	}
	if status.Acquired != "" || status.Path != "" || status.ServerID != "" {
		return fmt.Errorf("conflicting resource retained ownership")
	}
	return nil
}
