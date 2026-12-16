package scheme_test

import (
	"testing"

	"k8s.io/apimachinery/pkg/runtime/schema"

	core "github.com/alexandrust88/openbao-config-operator/api/core/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/api/scheme"
	sys "github.com/alexandrust88/openbao-config-operator/api/sys/v1alpha1"
)

func TestBuildAcrossGroups(t *testing.T) {
	var combined scheme.Builder
	s, err := combined.RegisterAll(core.SchemeBuilder).RegisterAll(sys.SchemeBuilder).Build()
	if err != nil {
		t.Fatal(err)
	}
	for group, kind := range map[schema.GroupVersion]string{core.GroupVersion: "BaoServer", sys.GroupVersion: "Audit"} {
		for _, name := range []string{kind, kind + "List", "ListOptions"} {
			gvk := group.WithKind(name)
			if !s.Recognizes(gvk) {
				t.Errorf("missing registration for %s", gvk)
			}
		}
	}
}
