package engine

import (
	"context"
	"errors"
	"slices"
	"testing"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestLifecycleReenableDeletion(t *testing.T) {
	for _, mode := range []string{"Orphan to Delete", "Manage to Observe to Manage"} {
		t.Run(mode, func(t *testing.T) {
			h := newHarness(t, testAdapter{}, newResource(testName))
			h.mustReconcile()
			acquired := h.get().Status.Acquired
			if mode == "Manage to Observe to Manage" {
				obj := h.get()
				obj.Spec.DeletionPolicy = commonv1alpha1.DeletionPolicyDelete
				h.update(obj)
				h.mustReconcile()
				obj = h.get()
				obj.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyObserve
				h.update(obj)
				h.mustReconcile()
				if slices.Contains(h.get().Finalizers, DefaultFinalizer) {
					t.Fatal("Observe retained deletion finalizer")
				}
			}
			obj := h.get()
			obj.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyManage
			obj.Spec.DeletionPolicy = commonv1alpha1.DeletionPolicyDelete
			h.update(obj)
			h.mustReconcile()
			obj = h.get()
			if !slices.Contains(obj.Finalizers, DefaultFinalizer) || obj.Status.Acquired != acquired {
				t.Fatalf("ownership/finalizer not restored: %+v", obj)
			}
			if h.writes() != 1 || h.store.deleteCount() != 0 {
				t.Fatalf("policy transitions mutated remote object: writes=%d deletes=%d", h.writes(), h.store.deleteCount())
			}
			h.deleteResource()
			h.mustReconcile()
			if _, found := h.store.get(policyPath); found || h.store.deleteCount() != 1 {
				t.Fatal("Delete was not restored after policy transition")
			}
			h.mustReconcile()
			if h.store.deleteCount() != 1 {
				t.Fatal("repeated reconcile repeated completed deletion")
			}
		})
	}
}

func TestLifecyclePausedDeletionResumes(t *testing.T) {
	for _, scope := range []string{"resource", "namespace", "server"} {
		t.Run(scope, func(t *testing.T) {
			ns := &corev1.Namespace{ObjectMeta: metav1.ObjectMeta{Name: testNamespace}}
			h := newHarness(t, testAdapter{}, deletable(newResource(testName)), ns)
			server := &v2ServerConns{fakeConnections: h.conns, keys: map[string]string{"bao": v2ServerOne}}
			h.r.conns = server
			h.mustReconcile()
			switch scope {
			case "resource":
				h.update(v2Paused(h.get()))
			case "namespace":
				ns.Annotations = map[string]string{commonv1alpha1.AnnotationPaused: annotationTrue}
				if err := h.k8s.Update(context.Background(), ns); err != nil {
					t.Fatal(err)
				}
			case "server":
				server.paused = true
			}
			h.deleteResource()
			reads, writes := h.store.counts()
			for range 3 {
				h.mustReconcile()
			}
			obj := h.get()
			assertCondition(t, obj, commonv1alpha1.ConditionSynced, metav1.ConditionFalse, commonv1alpha1.ReasonPaused)
			if gotReads, gotWrites := h.store.counts(); gotReads != reads || gotWrites != writes || h.store.deleteCount() != 0 {
				t.Fatal("paused deletion contacted OpenBao")
			}
			if !slices.Contains(obj.Finalizers, DefaultFinalizer) {
				t.Fatal("paused deletion released finalizer")
			}
			switch scope {
			case "resource":
				delete(obj.Annotations, commonv1alpha1.AnnotationPaused)
				h.update(obj)
			case "namespace":
				delete(ns.Annotations, commonv1alpha1.AnnotationPaused)
				if err := h.k8s.Update(context.Background(), ns); err != nil {
					t.Fatal(err)
				}
			case "server":
				server.paused = false
			}
			h.mustReconcile()
			if _, found := h.store.get(policyPath); found || h.store.deleteCount() != 1 {
				t.Fatal("unpaused deletion did not finish")
			}
		})
	}
}

type lifecycleDeleteAdapter struct {
	testAdapter
	failure *error
}

func (a lifecycleDeleteAdapter) Delete(ctx context.Context, c openbao.Client, obj *testResource) error {
	if *a.failure != nil {
		return *a.failure
	}
	return c.Delete(ctx, a.Path(obj))
}

func TestLifecycleRemoteDeletionRecovers(t *testing.T) {
	for _, failure := range []error{
		&openbao.ResponseError{StatusCode: 403, Errors: []string{"permission denied"}},
		&openbao.ResponseError{StatusCode: 503, Errors: []string{"service unavailable"}},
		context.DeadlineExceeded,
	} {
		t.Run(failure.Error(), func(t *testing.T) {
			pending := failure
			h := newHarness(t, lifecycleDeleteAdapter{failure: &pending}, deletable(newResource(testName)))
			h.mustReconcile()
			h.deleteResource()
			for range 3 {
				if _, err := h.reconcile(); !errors.Is(err, failure) {
					t.Fatalf("cleanup error = %v, want %v", err, failure)
				}
				obj := h.get()
				assertCondition(t, obj, commonv1alpha1.ConditionSynced, metav1.ConditionFalse, commonv1alpha1.ReasonCleanupBlocked)
				if !slices.Contains(obj.Finalizers, DefaultFinalizer) {
					t.Fatal("remote failure released finalizer")
				}
			}
			if _, found := h.store.get(policyPath); !found || h.store.deleteCount() != 0 {
				t.Fatal("failed deletion changed remote object")
			}
			pending = nil
			h.mustReconcile()
			if err := h.k8s.Get(context.Background(), client.ObjectKey{Namespace: testNamespace, Name: testName}, &testResource{}); !apierrors.IsNotFound(err) {
				t.Fatalf("cleanup did not remove Kubernetes object: %v", err)
			}
			if _, found := h.store.get(policyPath); found || h.store.deleteCount() != 1 {
				t.Fatal("remote cleanup did not complete exactly once")
			}
		})
	}
}

func TestLifecycleGuardedDeletionCanBecomeOrphan(t *testing.T) {
	h := newHarness(t, v2DestructiveAdapter{}, deletable(newResource(testName)))
	h.mustReconcile()
	h.deleteResource()
	h.mustReconcile()
	obj := h.get()
	assertCondition(t, obj, commonv1alpha1.ConditionSynced, metav1.ConditionFalse, commonv1alpha1.ReasonDeleteGuarded)
	h.conns.setErr(ErrConnectionNotReady)
	obj.Spec.DeletionPolicy = commonv1alpha1.DeletionPolicyOrphan
	h.update(obj)
	h.mustReconcile()
	if err := h.k8s.Get(context.Background(), client.ObjectKey{Namespace: testNamespace, Name: testName}, &testResource{}); !apierrors.IsNotFound(err) {
		t.Fatalf("Orphan did not release blocked deletion: %v", err)
	}
	if _, found := h.store.get(policyPath); !found || h.store.deleteCount() != 0 {
		t.Fatal("Orphan removed guarded remote data")
	}
}

func TestLifecycleCleanupPreservesOtherFinalizers(t *testing.T) {
	const otherFinalizer = "example.test/retention"
	obj := deletable(newResource(testName))
	obj.Finalizers = []string{otherFinalizer}
	h := newHarness(t, testAdapter{}, obj)
	h.mustReconcile()
	h.deleteResource()
	h.mustReconcile()
	if got := h.get().Finalizers; !slices.Equal(got, []string{otherFinalizer}) {
		t.Fatalf("unrelated finalizer changed: %v", got)
	}
	for range 3 {
		h.mustReconcile()
	}
	if _, found := h.store.get(policyPath); found || h.store.deleteCount() != 1 {
		t.Fatal("cleanup repeated a remote deletion while another finalizer retained the CR")
	}
}

func TestLifecycleDeleteRejectsMismatchedRecordedPath(t *testing.T) {
	for _, path := range []string{"adminx/sys/policies/acl/p", "other/sys/policies/acl/p", "admin", "admin//sys/policies/acl/p"} {
		t.Run(path, func(t *testing.T) {
			obj := deletable(newResource(testName))
			obj.Finalizers = []string{DefaultFinalizer}
			obj.Status = commonv1alpha1.ResourceStatus{
				Acquired: commonv1alpha1.AcquiredCreated, Namespace: litAdmin, Path: path,
			}
			h := newHarness(t, testAdapter{}, obj)
			h.deleteResource()
			if _, err := h.reconcile(); err == nil {
				t.Fatal("inconsistent status allowed remote cleanup")
			}
			if got := h.store.deleteCount(); got != 0 {
				t.Fatalf("issued %d remote deletes", got)
			}
			got := h.get()
			assertCondition(t, got, commonv1alpha1.ConditionSynced, metav1.ConditionFalse, commonv1alpha1.ReasonCleanupBlocked)
			if !slices.Contains(got.Finalizers, DefaultFinalizer) {
				t.Fatal("cleanup released the finalizer")
			}
		})
	}
}
