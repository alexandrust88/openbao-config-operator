package engine

import (
	"context"
	"testing"
	"time"

	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
)

func TestDuplicateResourceAcrossConnectionsAndNamespaces(t *testing.T) {
	for _, policy := range []commonv1alpha1.CreationPolicy{
		commonv1alpha1.CreationPolicyCreate,
		commonv1alpha1.CreationPolicyAdopt,
		commonv1alpha1.CreationPolicyCreateOrAdopt,
	} {
		t.Run(string(policy), func(t *testing.T) {
			now := time.Now()
			owner := v2At(v2Older, now.Add(-time.Hour), "owner-uid")
			owner.Namespace = "other-team"
			owner.Spec.ConnectionRef.Name = "owner-connection"
			duplicate := deletable(v2At(testName, now, "duplicate-uid"))
			duplicate.Spec.CreationPolicy = policy
			duplicate.Spec.Data[keyPolicy] = "competing-policy"
			h := newHarness(t, v2SharedAdapter{}, owner, duplicate)
			h.useServer(h.store, clusterOne)
			ownerKey := client.ObjectKeyFromObject(owner)
			if _, err := h.r.Reconcile(context.Background(), ctrl.Request{NamespacedName: ownerKey}); err != nil {
				t.Fatal(err)
			}
			h.mustReconcile()
			got := h.get()
			assertCondition(t, got, commonv1alpha1.ConditionReady, metav1.ConditionFalse, commonv1alpha1.ReasonConflict)
			assertCondition(t, got, commonv1alpha1.ConditionSynced, metav1.ConditionFalse, commonv1alpha1.ReasonConflict)
			if got.Status.Acquired != "" || got.Status.Path != "" {
				t.Fatalf("duplicate acquired ownership: %+v", got.Status)
			}
			if payload, ok := h.store.get(v2SharedAbs); !ok || payload[keyPolicy] != testPolicyText || h.writes() != 1 {
				t.Fatalf("duplicate changed the owner's remote object: %v, writes=%d", payload, h.writes())
			}
			h.deleteResource()
			h.mustReconcile()
			if err := h.k8s.Get(context.Background(), client.ObjectKeyFromObject(duplicate), &testResource{}); !apierrors.IsNotFound(err) {
				t.Fatalf("deleted duplicate still exists: %v", err)
			}
			if payload, ok := h.store.get(v2SharedAbs); !ok || payload[keyPolicy] != testPolicyText || h.store.deleteCount() != 0 {
				t.Fatal("deleting the duplicate deleted or changed the owner's remote object")
			}
			if _, err := h.r.Reconcile(context.Background(), ctrl.Request{NamespacedName: ownerKey}); err != nil {
				t.Fatal(err)
			}
			if h.writes() != 1 {
				t.Fatal("owner did not remain settled after duplicate deletion")
			}
		})
	}
}

func TestDuplicateResourceAfterOwnerRemoval(t *testing.T) {
	for _, deletion := range []commonv1alpha1.DeletionPolicy{
		commonv1alpha1.DeletionPolicyDelete,
		commonv1alpha1.DeletionPolicyOrphan,
	} {
		t.Run(string(deletion), func(t *testing.T) {
			now := time.Now()
			owner := v2At(v2Older, now.Add(-time.Hour), "owner-uid")
			owner.Spec.DeletionPolicy = deletion
			duplicate := v2At(testName, now, "duplicate-uid")
			duplicate.Spec.Data[keyPolicy] = "replacement-policy"
			h := newHarness(t, v2SharedAdapter{}, owner, duplicate)
			if _, err := h.reconcileName(v2Older); err != nil {
				t.Fatal(err)
			}
			h.mustReconcile()
			assertCondition(t, h.get(), commonv1alpha1.ConditionReady, metav1.ConditionFalse, commonv1alpha1.ReasonConflict)
			if err := h.k8s.Delete(context.Background(), h.getName(v2Older)); err != nil {
				t.Fatal(err)
			}
			if _, err := h.reconcileName(v2Older); err != nil {
				t.Fatal(err)
			}
			h.mustReconcile()
			if deletion == commonv1alpha1.DeletionPolicyOrphan {
				assertCondition(t, h.get(), commonv1alpha1.ConditionReady, metav1.ConditionFalse, commonv1alpha1.ReasonConflict)
				if payload, ok := h.store.get(v2SharedAbs); !ok || payload[keyPolicy] != testPolicyText || h.writes() != 1 {
					t.Fatal("Create took over the orphaned object")
				}
				obj := h.get()
				obj.Spec.CreationPolicy = commonv1alpha1.CreationPolicyAdopt
				h.update(obj)
				h.mustReconcile()
			}
			assertCondition(t, h.get(), commonv1alpha1.ConditionReady, metav1.ConditionTrue, commonv1alpha1.ReasonAvailable)
			if payload, ok := h.store.get(v2SharedAbs); !ok || payload[keyPolicy] != "replacement-policy" || h.writes() != 2 {
				t.Fatalf("replacement was not applied exactly once: %v, writes=%d", payload, h.writes())
			}
			h.mustReconcile()
			if h.writes() != 2 {
				t.Fatal("replacement did not settle")
			}
		})
	}
}
