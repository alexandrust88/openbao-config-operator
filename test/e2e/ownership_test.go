//go:build e2e

package e2e

import (
	"encoding/json"
	"fmt"
	"time"

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
)

func testDuplicateOwnership() {
	const name = "e2e-policy-contender"
	original := bao("policy", "read", "e2e-policy")
	for _, candidate := range []struct {
		apiVersion string
		kind       string
		resource   string
		fields     string
	}{
		{"sys.obco.dev/v1alpha1", "ACLPolicy", policyResource, "name: e2e-policy\n  policy: 'path \"secret/data/e2e/app\" { capabilities = [\"delete\"] }'"},
		{"core.obco.dev/v1alpha1", "BaoEndpoint", endpointResource, "path: sys/policies/acl/e2e-policy\n  data:\n    policy: 'path \"secret/data/e2e/app\" { capabilities = [\"delete\"] }'"},
	} {
		By("rejecting a competing " + candidate.kind + " without changing the existing policy")
		manifest := fmt.Sprintf(`apiVersion: %s
kind: %s
metadata:
  name: %s
  namespace: %s
  annotations:
    obco.dev/allow-destructive-delete: "true"
spec:
  connectionRef:
    name: openbao
  creationPolicy: CreateOrAdopt
  deletionPolicy: Delete
  %s
`, candidate.apiVersion, candidate.kind, name, tenantNamespace, candidate.fields)
		mustRunStdin(manifest, "apply", "-f", "-")
		DeferCleanup(func(resource string) {
			mustRun("kubectl", "-n", tenantNamespace, "delete", resource, name, "--ignore-not-found", "--wait", "--timeout=2m")
		}, candidate.resource)
		Eventually(conditionField).WithArguments(tenantNamespace, candidate.resource, name, "Synced", "reason").Should(Equal("Conflict"))
		Expect(condition(candidate.resource, name, "Ready")).To(Equal("False"))
		var obj struct {
			Status commonv1alpha1.ResourceStatus `json:"status"`
		}
		raw := mustRun("kubectl", "-n", tenantNamespace, "get", candidate.resource, name, "-o", "json")
		Expect(json.Unmarshal([]byte(raw), &obj)).To(Succeed())
		Expect(obj.Status.Acquired).To(BeEmpty())
		Expect(obj.Status.Path).To(BeEmpty())
		Expect(obj.Status.ServerID).To(BeEmpty())
		Consistently(func() (string, error) { return baoRun("policy", "read", "e2e-policy") }).
			WithTimeout(driftInterval * 5 / 2).WithPolling(5 * time.Second).Should(Equal(original))
		mustRun("kubectl", "-n", tenantNamespace, "delete", candidate.resource, name, "--wait", "--timeout=2m")
		Expect(bao("policy", "read", "e2e-policy")).To(Equal(original))
		Eventually(condition).WithArguments(policyResource, "e2e-policy", "Ready").Should(Equal("True"))
	}
}
