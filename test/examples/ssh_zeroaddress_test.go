package examples

import (
	"path/filepath"
	"strings"
	"testing"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"sigs.k8s.io/controller-runtime/pkg/client"
)

func TestSSHZeroAddressConfigValidation(t *testing.T) {
	root, err := filepath.Abs(filepath.Join("..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	k8s := secretsStartEnv(t, root, []string{"secrets.obco.dev_sshzeroaddressconfigs.yaml"})
	ctx := t.Context()
	if err := k8s.Create(ctx, &corev1.Namespace{ObjectMeta: metav1.ObjectMeta{Name: "openbao-config"}}); err != nil {
		t.Fatal(err)
	}
	obj := secretsDecode(t, filepath.Join(root, "examples/secrets/sshzeroaddressconfig.yaml"))[0]
	if err := k8s.Create(ctx, obj, client.DryRunAll, client.FieldValidation("Strict")); err != nil {
		t.Fatal(err)
	}
	emailRole := obj.DeepCopy()
	if err := unstructured.SetNestedSlice(emailRole.Object, []any{"operator@example.test"}, "spec", "roles"); err != nil {
		t.Fatal(err)
	}
	if err := k8s.Create(ctx, emailRole, client.DryRunAll, client.FieldValidation("Strict")); err != nil {
		t.Fatalf("valid SSH role name rejected: %v", err)
	}
	for _, tt := range []struct {
		name    string
		mutate  func(*unstructured.Unstructured)
		message string
	}{
		{"unacknowledged bypass", func(o *unstructured.Unstructured) {
			_ = unstructured.SetNestedField(o.Object, false, "spec", "allowAnyAddress")
		}, "allowAnyAddress must acknowledge"},
		{"missing acknowledgement", func(o *unstructured.Unstructured) {
			unstructured.RemoveNestedField(o.Object, "spec", "allowAnyAddress")
		}, "allowAnyAddress"},
		{"empty roles", func(o *unstructured.Unstructured) {
			_ = unstructured.SetNestedSlice(o.Object, []any{}, "spec", "roles")
		}, "roles"},
		{"duplicate roles", func(o *unstructured.Unstructured) {
			_ = unstructured.SetNestedSlice(o.Object, []any{"operator", "operator"}, "spec", "roles")
		}, "roles"},
		{"invalid role", func(o *unstructured.Unstructured) {
			_ = unstructured.SetNestedSlice(o.Object, []any{"../operator"}, "spec", "roles")
		}, "roles"},
		{"invalid mount", func(o *unstructured.Unstructured) {
			_ = unstructured.SetNestedField(o.Object, "/ssh", "spec", "mountPath")
		}, "mountPath"},
	} {
		t.Run(tt.name, func(t *testing.T) {
			invalid := obj.DeepCopy()
			tt.mutate(invalid)
			err := k8s.Create(ctx, invalid, client.DryRunAll)
			if err == nil || !strings.Contains(err.Error(), tt.message) {
				t.Fatalf("expected %s rejection, got %v", tt.message, err)
			}
		})
	}
	unstructured.RemoveNestedField(obj.Object, "spec", "mountPath")
	unstructured.RemoveNestedField(obj.Object, "spec", "deletionPolicy")
	if err := k8s.Create(ctx, obj); err != nil {
		t.Fatal(err)
	}
	mount, _, _ := unstructured.NestedString(obj.Object, "spec", "mountPath")
	policy, _, _ := unstructured.NestedString(obj.Object, "spec", "deletionPolicy")
	if mount != "ssh" || policy != "Orphan" {
		t.Fatalf("incorrect defaults: mount=%s deletionPolicy=%s", mount, policy)
	}
	_ = unstructured.SetNestedField(obj.Object, "other", "spec", "mountPath")
	if err := k8s.Update(ctx, obj); err == nil || !strings.Contains(err.Error(), "mountPath is immutable") {
		t.Fatalf("expected immutable mount, got %v", err)
	}
}
