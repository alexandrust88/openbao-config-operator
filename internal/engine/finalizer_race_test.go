package engine

import (
	"context"
	"errors"
	"testing"

	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/interceptor"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
)

func TestReconcileStopsWhenResourceDisappearsBeforeFinalizer(t *testing.T) {
	for _, mode := range []string{"add", "remove for orphan", "remove for observe"} {
		t.Run(mode, func(t *testing.T) {
			obj := deletable(newResource(testName))
			if mode != "add" {
				obj.Finalizers = []string{DefaultFinalizer}
			}
			switch mode {
			case "remove for orphan":
				obj.Spec.DeletionPolicy = commonv1alpha1.DeletionPolicyOrphan
			case "remove for observe":
				obj.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyObserve
			}
			h := newHarness(t, testAdapter{}, obj)
			h.r.client = interceptor.NewClient(h.k8s.(client.WithWatch), interceptor.Funcs{
				Patch: func(ctx context.Context, c client.WithWatch, obj client.Object, patch client.Patch, opts ...client.PatchOption) error {
					stored := h.get()
					stored.Finalizers = nil
					if err := c.Update(ctx, stored); err != nil {
						return err
					}
					if err := c.Delete(ctx, stored); err != nil {
						return err
					}
					return c.Patch(ctx, obj, patch, opts...)
				},
			})
			res, err := h.reconcile()
			if err != nil || res.RequeueAfter != 0 {
				t.Errorf("deleted primary should finish without retry: result=%+v, err=%v", res, err)
			}
			if h.store.reads != 0 || h.writes() != 0 || h.store.deleteCount() != 0 {
				t.Fatalf("remote operations after primary disappeared: reads=%d writes=%d deletes=%d",
					h.store.reads, h.writes(), h.store.deleteCount())
			}
		})
	}
}

func TestReconcileReturnsFinalizerPatchError(t *testing.T) {
	h := newHarness(t, testAdapter{}, deletable(newResource(testName)))
	patchErr := errors.New("API server unavailable")
	h.r.client = interceptor.NewClient(h.k8s.(client.WithWatch), interceptor.Funcs{
		Patch: func(context.Context, client.WithWatch, client.Object, client.Patch, ...client.PatchOption) error {
			return patchErr
		},
	})
	res, err := h.reconcile()
	if !errors.Is(err, patchErr) || res.RequeueAfter != 0 {
		t.Fatalf("patch error should use controller backoff: result=%+v, err=%v", res, err)
	}
	if h.writes() != 0 {
		t.Fatal("wrote without persisting the finalizer")
	}
}

func TestCleanupForgetsResourceAlreadyDeleted(t *testing.T) {
	h := newHarness(t, testAdapter{}, newResource(testName))
	obj := h.get()
	key := client.ObjectKeyFromObject(obj)
	h.r.applied.Store(key, "last-applied")
	if err := h.k8s.Delete(context.Background(), obj); err != nil {
		t.Fatal(err)
	}
	obj.Finalizers = []string{DefaultFinalizer}
	res, err := h.r.reconcileDelete(context.Background(), obj, obj.DeepCopyObject().(client.Object))
	if err != nil || res.RequeueAfter != 0 {
		t.Fatalf("cleanup of missing primary should succeed: result=%+v, err=%v", res, err)
	}
	if _, retained := h.r.applied.Load(key); retained {
		t.Fatal("cleanup retained deleted resource bookkeeping")
	}
	if h.writes() != 0 || h.store.deleteCount() != 0 {
		t.Fatal("cleanup of unowned resource made remote changes")
	}
}
