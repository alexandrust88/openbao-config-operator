//go:build e2e

package e2e

import (
	"encoding/json"

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"
	authorizationv1 "k8s.io/api/authorization/v1"
	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
)

func testManagerSecurity() {
	By("checking the admitted manager pods, including the standby")
	Expect(mustRun("kubectl", "-n", operatorNamespace, "get", "serviceaccount", releaseName,
		"-o", "jsonpath={.automountServiceAccountToken}")).To(Equal("false"))
	var pods corev1.PodList
	out := mustRun("kubectl", "-n", operatorNamespace, "get", "pods", "-l", "app.kubernetes.io/instance="+releaseName, "-o", "json")
	Expect(json.Unmarshal([]byte(out), &pods)).To(Succeed())
	ready := 0
	for _, pod := range pods.Items {
		if pod.DeletionTimestamp != nil {
			continue
		}
		Expect(podReady(pod)).To(BeTrue(), pod.Name)
		ready++
		spec := pod.Spec
		Expect(spec.ServiceAccountName).To(Equal(releaseName))
		Expect(spec.AutomountServiceAccountToken).To(HaveValue(BeTrue()))
		Expect(spec.HostNetwork || spec.HostPID || spec.HostIPC).To(BeFalse())
		Expect(spec.InitContainers).To(BeEmpty())
		Expect(spec.EphemeralContainers).To(BeEmpty())
		for _, volume := range spec.Volumes {
			Expect(volume.HostPath).To(BeNil())
		}
		Expect(spec.SecurityContext).NotTo(BeNil())
		Expect(spec.SecurityContext.RunAsNonRoot).To(HaveValue(BeTrue()))
		Expect(spec.SecurityContext.RunAsUser).To(HaveValue(Equal(int64(65532))))
		Expect(spec.SecurityContext.RunAsGroup).To(HaveValue(Equal(int64(65532))))
		Expect(spec.Containers).To(HaveLen(1))
		manager := spec.Containers[0]
		Expect(manager.Name).To(Equal("manager"))
		sc := manager.SecurityContext
		Expect(sc).NotTo(BeNil())
		Expect(sc.AllowPrivilegeEscalation).To(HaveValue(BeFalse()))
		Expect(sc.Privileged).To(HaveValue(BeFalse()))
		Expect(sc.ReadOnlyRootFilesystem).To(HaveValue(BeTrue()))
		Expect(sc.RunAsNonRoot).To(HaveValue(BeTrue()))
		Expect(sc.SeccompProfile).NotTo(BeNil())
		Expect(sc.SeccompProfile.Type).To(Equal(corev1.SeccompProfileTypeRuntimeDefault))
		Expect(sc.Capabilities).NotTo(BeNil())
		Expect(sc.Capabilities.Add).To(BeEmpty())
		Expect(sc.Capabilities.Drop).To(ContainElement(corev1.Capability("ALL")))
	}
	Expect(ready).To(Equal(2))

	By("asking the API server about the manager's effective permissions")
	const lease = "openbao-config-operator.openbaoconfig.io"
	const coordination = "coordination.k8s.io"
	for _, tc := range []struct {
		allow                                               bool
		verb, group, resource, subresource, namespace, name string
	}{
		{true, "create", coordination, "leases", "", operatorNamespace, ""},
		{true, "get", coordination, "leases", "", operatorNamespace, lease},
		{true, "update", coordination, "leases", "", operatorNamespace, lease},
		{true, "get", "", "configmaps", "", tenantNamespace, "ca"},
		{true, "get", "", "secrets", "", tenantNamespace, "input"},
		{true, "create", "", "serviceaccounts", "token", tenantNamespace, "tenant"},
		{true, "patch", "sys.obco.dev", "aclpolicies", "status", tenantNamespace, "example"},
		{false, "get", coordination, "leases", "", operatorNamespace, "other"},
		{false, "update", coordination, "leases", "", operatorNamespace, "other"},
		{false, "delete", coordination, "leases", "", operatorNamespace, lease},
		{false, "list", coordination, "leases", "", operatorNamespace, ""},
		{false, "create", coordination, "leases", "", tenantNamespace, ""},
		{false, "update", "", "configmaps", "", operatorNamespace, "ca"},
		{false, "delete", "", "secrets", "", tenantNamespace, "input"},
		{false, "create", "", "pods", "", operatorNamespace, ""},
		{false, "create", "", "pods", "exec", operatorNamespace, "manager"},
		{false, "create", "rbac.authorization.k8s.io", "clusterrolebindings", "", "", ""},
	} {
		attrs := authorizationv1.ResourceAttributes{
			Verb: tc.verb, Group: tc.group, Resource: tc.resource, Subresource: tc.subresource,
			Namespace: tc.namespace, Name: tc.name,
		}
		request := authorizationv1.SubjectAccessReview{
			TypeMeta: metav1.TypeMeta{APIVersion: "authorization.k8s.io/v1", Kind: "SubjectAccessReview"},
			Spec: authorizationv1.SubjectAccessReviewSpec{
				User:               "system:serviceaccount:" + operatorNamespace + ":" + releaseName,
				Groups:             []string{"system:authenticated", "system:serviceaccounts", "system:serviceaccounts:" + operatorNamespace},
				ResourceAttributes: &attrs,
			},
		}
		body, err := json.Marshal(request)
		Expect(err).NotTo(HaveOccurred())
		response, err := runStdin(string(body), "kubectl", "create", "--raw", "/apis/authorization.k8s.io/v1/subjectaccessreviews", "-f", "-")
		Expect(err).NotTo(HaveOccurred())
		var review authorizationv1.SubjectAccessReview
		Expect(json.Unmarshal([]byte(response), &review)).To(Succeed())
		Expect(review.Status.EvaluationError).To(BeEmpty())
		Expect(review.Status.Allowed).To(Equal(tc.allow), "unexpected authorization for %+v", attrs)
	}
}
