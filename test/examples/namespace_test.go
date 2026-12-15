package examples

import (
	"path/filepath"
	"strings"
	"testing"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"sigs.k8s.io/controller-runtime/pkg/client"
)

func TestOpenBaoNamespaceAdmission(t *testing.T) {
	root, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}
	cases := map[string]string{
		"DatabaseStaticRole": "secrets",
		"RabbitMQConfig":     "secrets",
		"PKIACMEConfig":      "secrets",
		"KeyRotationConfig":  "sys",
	}
	crds := make([]string, 0, len(cases))
	for kind, group := range cases {
		crds = append(crds, group+".obco.dev_"+strings.ToLower(kind)+"s.yaml")
	}
	k8s := secretsStartEnv(t, root, crds)
	ctx := t.Context()
	if err := k8s.Create(ctx, &corev1.Namespace{ObjectMeta: metav1.ObjectMeta{Name: "openbao-config"}}); err != nil {
		t.Fatal(err)
	}
	for kind, group := range cases {
		t.Run(kind, func(t *testing.T) {
			path := filepath.Join(root, "examples", group, strings.ToLower(kind)+".yaml")
			for _, obj := range secretsDecode(t, path) {
				if obj.GetKind() != kind {
					continue
				}
				if err := unstructured.SetNestedField(obj.Object, "team-a/apps", "spec", "openbaoNamespace"); err != nil {
					t.Fatal(err)
				}
				if err := k8s.Create(ctx, obj, client.FieldValidation("Strict")); err != nil {
					t.Fatal(err)
				}
				if got, _, err := unstructured.NestedString(obj.Object, "spec", "openbaoNamespace"); err != nil || got != "team-a/apps" {
					t.Fatalf("namespace after admission = %q, err = %v", got, err)
				}
				if err := unstructured.SetNestedField(obj.Object, "team-b/apps", "spec", "openbaoNamespace"); err != nil {
					t.Fatal(err)
				}
				if err := k8s.Update(ctx, obj, client.DryRunAll); !apierrors.IsInvalid(err) || !strings.Contains(err.Error(), "openbaoNamespace is immutable") {
					t.Fatalf("namespace reassignment returned %v", err)
				}
				return
			}
			t.Fatalf("no %s in %s", kind, path)
		})
	}
}
