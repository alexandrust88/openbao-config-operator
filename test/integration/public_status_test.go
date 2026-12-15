//go:build integration

package integration

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"testing"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	sysv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/sys/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestIntegrationKVMetadataPublicStatus(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := gapsSetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/status-child", nil)
	for _, ns := range []string{"", "status-child"} {
		name := "root"
		if ns != "" {
			name = "child"
		}
		t.Run(name, func(t *testing.T) {
			bao := e.bao.WithNamespace(ns)
			mustWrite(ctx, t, bao, "sys/mounts/status-kv", map[string]any{"type": "kv", "options": map[string]any{"version": "2"}})
			obj := &secretsv1alpha1.KVSecretMetadata{ObjectMeta: metav1.ObjectMeta{Name: "status-kv-" + name, Namespace: namespace}, Spec: secretsv1alpha1.KVSecretMetadataSpec{ResourceSpec: secretsResourceSpec(commonv1alpha1.DeletionPolicyOrphan), MountPath: "status-kv", Path: "app", MaxVersions: new(int32(5))}}
			obj.Spec.Namespace = ns
			mustCreate(ctx, t, e.k8s, obj)
			waitFor(t, "metadata initial public status", func() error {
				if err := expectReady(ctx, e.k8s, obj); err != nil {
					return err
				}
				if !engine.Reconciled(obj) || obj.Status.DataVersion == nil || *obj.Status.DataVersion != 0 || obj.Status.MetadataVersion == nil || *obj.Status.MetadataVersion != 1 || obj.Status.RemoteCreatedTime == nil {
					return fmt.Errorf("metadata observations not current")
				}
				return nil
			})
			created := obj.Status.RemoteCreatedTime.DeepCopy()
			mustWrite(ctx, t, bao, "status-kv/data/app", map[string]any{"data": map[string]any{"opaque": "not-for-status"}})
			current, err := bao.Read(ctx, "status-kv/metadata/app")
			if err != nil {
				t.Fatal(err)
			}
			mustWrite(ctx, t, bao, "status-kv/metadata/app", map[string]any{"max_versions": 5, "custom_metadata": current["custom_metadata"]})
			waitFor(t, "metadata observes external versions", func() error {
				if err := e.k8s.Get(ctx, client.ObjectKeyFromObject(obj), obj); err != nil {
					return err
				}
				if obj.Status.DataVersion == nil || *obj.Status.DataVersion != 1 || obj.Status.MetadataVersion == nil || *obj.Status.MetadataVersion < 2 {
					return fmt.Errorf("versions not yet observed")
				}
				return nil
			})
			if !obj.Status.RemoteCreatedTime.Equal(created) {
				t.Fatal("metadata write changed remote creation time")
			}
			encoded, err := json.Marshal(obj.Status)
			if err != nil {
				t.Fatal(err)
			}
			if strings.Contains(string(encoded), "not-for-status") {
				t.Fatal("status contains secret data")
			}
			expectStableResourceVersion(ctx, t, e, obj)
			before := client.MergeFrom(obj.DeepCopy())
			obj.Spec.ManagementPolicy = commonv1alpha1.ManagementPolicyObserve
			if err := e.k8s.Patch(ctx, obj, before); err != nil {
				t.Fatal(err)
			}
			waitFor(t, "metadata Observe current generation", func() error {
				if err := e.k8s.Get(ctx, client.ObjectKeyFromObject(obj), obj); err != nil {
					return err
				}
				if !engine.Reconciled(obj) {
					return fmt.Errorf("Observe not settled")
				}
				return nil
			})
			if err := bao.Delete(ctx, "status-kv/metadata/app"); err != nil {
				t.Fatal(err)
			}
			waitFor(t, "missing metadata clears observations", func() error {
				if err := e.k8s.Get(ctx, client.ObjectKeyFromObject(obj), obj); err != nil {
					return err
				}
				if obj.Status.DataVersion != nil || obj.Status.MetadataVersion != nil || obj.Status.RemoteCreatedTime != nil {
					return fmt.Errorf("last observations not cleared")
				}
				return nil
			})
		})
	}
}

func TestIntegrationNamespacePublicStatus(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := sysCoreSetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/status-parent", nil)
	for _, parent := range []string{"", "status-parent"} {
		name := "root"
		if parent != "" {
			name = "child"
		}
		t.Run(name, func(t *testing.T) {
			obj := &sysv1alpha1.BaoNamespace{ObjectMeta: metav1.ObjectMeta{Name: "public-status-" + name, Namespace: namespace}, Spec: sysv1alpha1.BaoNamespaceSpec{ResourceSpec: sysCoreSpec(), Name: "public-status"}}
			obj.Spec.Namespace = parent
			mustCreate(ctx, t, e.k8s, obj)
			waitFor(t, "namespace public state", func() error {
				if err := expectReady(ctx, e.k8s, obj); err != nil {
					return err
				}
				if !engine.Reconciled(obj) || obj.Status.NamespaceUUID == "" || obj.Status.Locked == nil || *obj.Status.Locked || obj.Status.Tainted == nil || *obj.Status.Tainted {
					return fmt.Errorf("namespace observation not current")
				}
				return nil
			})
			bao := e.bao.WithNamespace(parent)
			remote, err := bao.Read(ctx, "sys/namespaces/public-status")
			if err != nil {
				t.Fatal(err)
			}
			if obj.Status.NamespaceUUID != remote["uuid"] || obj.Status.ID != remote["id"] || obj.Status.RemotePath != remote["path"] {
				t.Fatal("status differs from remote identity")
			}
			expectStableResourceVersion(ctx, t, e, obj)
			mustWrite(ctx, t, bao, "sys/namespaces/api-lock/lock/public-status", nil)
			waitFor(t, "namespace reports externally applied lock", func() error {
				if err := e.k8s.Get(ctx, client.ObjectKeyFromObject(obj), obj); err != nil {
					return err
				}
				if obj.Status.Locked == nil || !*obj.Status.Locked {
					return fmt.Errorf("lock not observed")
				}
				return nil
			})
			expectStableResourceVersion(ctx, t, e, obj)
		})
	}
}

func expectStableResourceVersion(ctx context.Context, t *testing.T, e env, obj client.Object) {
	t.Helper()
	version := obj.GetResourceVersion()
	stayFor(t, "unchanged observations do not patch Kubernetes status", 3*driftInterval, func() error {
		if err := e.k8s.Get(ctx, client.ObjectKeyFromObject(obj), obj); err != nil {
			return err
		}
		if obj.GetResourceVersion() != version {
			return fmt.Errorf("resourceVersion changed from %s to %s", version, obj.GetResourceVersion())
		}
		return nil
	})
}
