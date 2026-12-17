package examples

import (
	"encoding/json"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
)

func TestPortableIdentityExamples(t *testing.T) {
	literal := regexp.MustCompile(`"(mountAccessor|entityID|groupID|memberGroupID|methodID)":`)
	folders := []string{"examples/identity", "examples/access", "examples-generated/identity", "examples-generated/access"}
	for _, folder := range folders {
		files, err := filepath.Glob(filepath.Join("..", "..", folder, "*.yaml"))
		if err != nil || len(files) == 0 {
			t.Fatalf("find %s examples: %v", folder, err)
		}
		for _, file := range files {
			for _, obj := range secretsDecode(t, file) {
				raw, err := json.Marshal(obj.Object["spec"])
				if err != nil {
					t.Fatal(err)
				}
				if literal.Match(raw) || (obj.GetKind() == "OIDCProvider" && strings.Contains(string(raw), `"clientID":`)) {
					t.Errorf("%s: reference the object by name instead of copying a server-generated ID", file)
				}
			}
		}
	}
}

func TestServiceAccountPolicyMountReferences(t *testing.T) {
	for _, tc := range []struct{ file, policy, mount string }{
		{"10-serviceaccount-path.yaml", "sa-own-folder", "kubernetes"},
		{"40-child-namespace.yaml", "team-sa-own-folder", "team-kubernetes"},
	} {
		t.Run(tc.policy, func(t *testing.T) {
			for _, obj := range secretsDecode(t, filepath.Join("..", "..", "examples", "policies", "templated", tc.file)) {
				if obj.GetKind() != "ACLPolicy" || obj.GetName() != tc.policy {
					continue
				}
				name, _, err := unstructured.NestedString(obj.Object, "spec", "accessorRefs", "kubernetes", "authMountRef", "name")
				if err != nil || name != tc.mount {
					t.Fatalf("expected AuthMount %q, got %q (%v)", tc.mount, name, err)
				}
				policy, _, err := unstructured.NestedString(obj.Object, "spec", "policy")
				if err != nil || strings.Contains(policy, "identity.entity.aliases.auth_") {
					t.Fatalf("expected dynamic policy, got %q (%v)", policy, err)
				}
				for _, field := range []string{"namespace", "name"} {
					if !strings.Contains(policy, "{{identity.entity.aliases.${accessor:kubernetes}.metadata.service_account_"+field+"}}") {
						t.Errorf("missing templated ServiceAccount %s", field)
					}
				}
				return
			}
			t.Fatal("missing ACLPolicy")
		})
	}
}
