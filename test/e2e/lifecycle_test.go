//go:build e2e

package e2e

import (
	"encoding/json"
	"fmt"
	"maps"
	"strings"

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"
)

const lifecycleNamespace = "e2e-lifecycle"

var _ = Describe("resource deletion lifecycle", Ordered, func() {
	AfterEach(dumpDiagnosticsOnFailure)
	BeforeAll(func() {
		lifecycleNamespaceCreate(lifecycleNamespace)
		lifecycleApply("core.obco.dev/v1alpha1", "BaoServer", "", lifecycleNamespace, map[string]any{
			"address":           baoActiveAddress,
			"caBundle":          map[string]any{"configMapRef": map[string]any{"name": "openbao-ca", "namespace": openbaoNamespace, "key": "ca.crt"}},
			"allowedNamespaces": map[string]any{"matchLabels": map[string]string{"e2e.obco.dev/lifecycle": "true"}},
			"allowedAudiences":  []string{"openbao"},
		}, false)
		lifecycleApply("core.obco.dev/v1alpha1", "ClusterBaoConnection", "", lifecycleNamespace, map[string]any{
			"serverRef":         map[string]string{"name": lifecycleNamespace},
			"auth":              map[string]any{"kubernetes": map[string]any{"role": "openbao-config-operator", "injectedIdentity": map[string]any{}}},
			"allowedNamespaces": map[string]any{"matchLabels": map[string]string{"e2e.obco.dev/lifecycle": "true"}},
		}, false)
		mustRun("kubectl", "wait", "--for=condition=Ready", "--timeout=3m", "clusterbaoconnections.core.obco.dev/"+lifecycleNamespace)
	})
	AfterAll(func() {
		runBestEffort("kubectl", "delete", "namespace", lifecycleNamespace, "e2e-lifecycle-disposable", "--ignore-not-found", "--wait", "--timeout=3m")
		runBestEffort("kubectl", "delete", "clusterbaoconnections.core.obco.dev", lifecycleNamespace, "--ignore-not-found")
		runBestEffort("kubectl", "delete", serverResource, lifecycleNamespace, "--ignore-not-found")
		runBestEffort("kubectl", baoArgs("namespace", "delete", "-namespace=e2e-lifecycle-parent", "child")...)
		for _, remote := range []string{"e2e-lifecycle-retained", "e2e-lifecycle-parent", "e2e-lifecycle-disposable", "e2e-lifecycle-guards", "e2e-lifecycle-adoption", "e2e-lifecycle-kv-namespace"} {
			Eventually(func() error {
				if err := baoAbsent("", "sys/namespaces/"+remote); err == nil {
					return nil
				}
				_, err := baoRun("namespace", "delete", remote)
				return err
			}).Should(Succeed(), "cleanup namespace %s", remote)
			Eventually(baoAbsent).WithArguments("", "sys/namespaces/"+remote).Should(Succeed())
		}
		runBestEffort("kubectl", baoArgs("auth", "disable", "e2e-lifecycle-auth")...)
		for _, mount := range []string{"e2e-lifecycle-transit", "e2e-lifecycle-kv"} {
			runBestEffort("kubectl", baoArgs("secrets", "disable", mount)...)
		}
		for _, name := range []string{"e2e-lifecycle-root-orphan", "e2e-lifecycle-root-delete", "e2e-lifecycle-adopt-root"} {
			runBestEffort("kubectl", baoArgs("policy", "delete", name)...)
		}
	})

	It("preserves Orphan policies and removes Delete policies in root and child OpenBao namespaces", func() {
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", lifecycleNamespace, "e2e-lifecycle-retained", "", "Orphan", nil, false)
		lifecycleReady(lifecycleNamespace, openbaoNamespaceResource, "e2e-lifecycle-retained")
		for _, ns := range []string{"", "e2e-lifecycle-retained"} {
			scope := "root"
			if ns != "" {
				scope = "child"
			}
			for _, policy := range []string{"Orphan", "Delete"} {
				name := "e2e-lifecycle-" + scope + "-" + strings.ToLower(policy)
				lifecyclePolicy(lifecycleNamespace, name, ns, policy)
				expected := bao("read", "-namespace="+ns, "-field=policy", "sys/policies/acl/"+name)
				lifecycleDelete(policyResource, name)
				if policy == "Orphan" {
					Expect(bao("read", "-namespace="+ns, "-field=policy", "sys/policies/acl/"+name)).To(Equal(expected))
				} else {
					Eventually(baoAbsent).WithArguments(ns, "sys/policies/acl/"+name).Should(Succeed())
				}
			}
		}
		lifecycleDelete(openbaoNamespaceResource, "e2e-lifecycle-retained")
		Expect(bao("read", "-namespace=e2e-lifecycle-retained", "-field=policy", "sys/policies/acl/e2e-lifecycle-child-orphan")).To(ContainSubstring("capabilities"))
	})

	It("blocks parent OpenBao namespace deletion until child namespaces are removed, then removes contained objects", func() {
		const parent = "e2e-lifecycle-parent"
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", lifecycleNamespace, parent, "", "Delete", nil, true)
		lifecycleReady(lifecycleNamespace, openbaoNamespaceResource, parent)
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", lifecycleNamespace, "e2e-lifecycle-child", parent, "Delete", map[string]any{"name": "child"}, true)
		lifecycleReady(lifecycleNamespace, openbaoNamespaceResource, "e2e-lifecycle-child")
		lifecyclePolicy(lifecycleNamespace, "e2e-lifecycle-contained", parent, "Orphan")
		lifecyclePolicy(lifecycleNamespace, "e2e-lifecycle-nested", parent+"/child", "Orphan")
		mustRun("kubectl", "-n", lifecycleNamespace, "delete", openbaoNamespaceResource, parent, "--wait=false")
		Eventually(conditionField).WithArguments(lifecycleNamespace, openbaoNamespaceResource, parent, "Synced", "reason").Should(Equal("CleanupBlocked"))
		Expect(conditionField(lifecycleNamespace, openbaoNamespaceResource, parent, "Synced", "message")).To(ContainSubstring("child namespaces"))
		Expect(mustRun("kubectl", "-n", lifecycleNamespace, "get", openbaoNamespaceResource, parent, "-o", "jsonpath={.metadata.deletionTimestamp}")).NotTo(BeEmpty())
		Expect(bao("read", "-field=path", "sys/namespaces/"+parent)).To(Equal(parent + "/"))
		Expect(bao("read", "-namespace="+parent+"/child", "-field=policy", "sys/policies/acl/e2e-lifecycle-nested")).To(ContainSubstring("capabilities"))
		lifecycleDelete(openbaoNamespaceResource, "e2e-lifecycle-child")
		mustRun("kubectl", "-n", lifecycleNamespace, "wait", "--for=delete", openbaoNamespaceResource+"/"+parent, "--timeout=3m")
		Eventually(baoAbsent).WithArguments("", "sys/namespaces/"+parent).Should(Succeed())
		for _, name := range []string{"e2e-lifecycle-contained", "e2e-lifecycle-nested"} {
			Eventually(conditionField).WithArguments(lifecycleNamespace, policyResource, name, "Ready", "status").Should(Equal("False"))
			Eventually(conditionField).WithArguments(lifecycleNamespace, policyResource, name, "Synced", "reason").Should(Equal("ReferenceNotReady"))
			lifecycleDelete(policyResource, name)
		}
		// Recreating the same namespace names must not resurrect their deleted policy data.
		bao("namespace", "create", parent)
		bao("namespace", "create", "-namespace="+parent, "child")
		Expect(baoAbsent(parent, "sys/policies/acl/e2e-lifecycle-contained")).To(Succeed())
		Expect(baoAbsent(parent+"/child", "sys/policies/acl/e2e-lifecycle-nested")).To(Succeed())
	})

	It("reports a missing auth mount to its managed role and recovers after the mount is recreated", func() {
		const mount = "e2e-lifecycle-auth"
		const role = "e2e-lifecycle-role"
		createMount := func() {
			lifecycleManaged("sys.obco.dev/v1alpha1", "AuthMount", lifecycleNamespace, mount, "", "Delete", map[string]any{"path": mount, "type": "approle"}, true)
			lifecycleReady(lifecycleNamespace, "authmounts.sys.obco.dev", mount)
		}
		createMount()
		lifecycleManaged("auth.obco.dev/v1alpha1", "AppRole", lifecycleNamespace, role, "", "Delete", map[string]any{"mountPath": mount, "tokenTTL": "5m"}, false)
		lifecycleReady(lifecycleNamespace, "approles.auth.obco.dev", role)
		lifecycleManaged("auth.obco.dev/v1alpha1", "AppRole", lifecycleNamespace, "e2e-lifecycle-delete-without-mount", "", "Delete", map[string]any{"mountPath": mount}, false)
		lifecycleReady(lifecycleNamespace, "approles.auth.obco.dev", "e2e-lifecycle-delete-without-mount")
		Expect(bao("read", "-field=token_ttl", "auth/"+mount+"/role/"+role)).To(Equal("300"))
		lifecycleDelete("authmounts.sys.obco.dev", mount)
		var mounts map[string]json.RawMessage
		Expect(json.Unmarshal([]byte(bao("auth", "list", "-format=json")), &mounts)).To(Succeed())
		Expect(mounts).NotTo(HaveKey(mount + "/"))
		Expect(baoAbsent("", "auth/"+mount+"/role/"+role)).To(Succeed())
		Eventually(conditionField).WithArguments(lifecycleNamespace, "approles.auth.obco.dev", role, "Ready", "status").Should(Equal("False"))
		Eventually(conditionField).WithArguments(lifecycleNamespace, "approles.auth.obco.dev", role, "Synced", "reason").Should(Equal("ReferenceNotReady"))
		By("releasing a child finalizer when its auth mount is already absent")
		lifecycleDelete("approles.auth.obco.dev", "e2e-lifecycle-delete-without-mount")
		createMount()
		lifecycleReady(lifecycleNamespace, "approles.auth.obco.dev", role)
		Expect(conditionField(lifecycleNamespace, "approles.auth.obco.dev", role, "Synced", "status")).To(Equal("True"))
		Expect(bao("read", "-field=token_ttl", "auth/"+mount+"/role/"+role)).To(Equal("300"))
		By("deleting the child before the mount without blocking cleanup")
		lifecycleDelete("approles.auth.obco.dev", role)
		Expect(baoAbsent("", "auth/"+mount+"/role/"+role)).To(Succeed())
		lifecycleDelete("authmounts.sys.obco.dev", mount)
	})

	It("holds destructive deletion until approved and allows retaining a guarded key instead", func() {
		const child = "e2e-lifecycle-guards"
		const mount = "e2e-lifecycle-transit"
		const keys = "transitkeys.secrets.obco.dev"
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", lifecycleNamespace, child, "", "Delete", nil, true)
		lifecycleReady(lifecycleNamespace, openbaoNamespaceResource, child)
		for _, scope := range []struct{ name, namespace string }{{"root", ""}, {"child", child}} {
			mountName := mount + "-" + scope.name
			lifecycleManaged("sys.obco.dev/v1alpha1", "SecretsMount", lifecycleNamespace, mountName, scope.namespace, "Delete", map[string]any{"path": mount, "type": "transit"}, true)
			lifecycleReady(lifecycleNamespace, "secretsmounts.sys.obco.dev", mountName)
			for _, outcome := range []string{"approve", "retain"} {
				name := "e2e-lifecycle-guard-" + scope.name + "-" + outcome
				lifecycleManaged("secrets.obco.dev/v1alpha1", "TransitKey", lifecycleNamespace, name, scope.namespace, "Delete", map[string]any{"mountPath": mount, "deletionAllowed": true}, false)
				lifecycleReady(lifecycleNamespace, keys, name)
				mustRun("kubectl", "-n", lifecycleNamespace, "delete", keys, name, "--wait=false")
				Eventually(conditionField).WithArguments(lifecycleNamespace, keys, name, "Synced", "reason").Should(Equal("DeleteGuarded"))
				Expect(mustRun("kubectl", "-n", lifecycleNamespace, "get", keys, name, "-o", "jsonpath={.metadata.finalizers}")).To(ContainSubstring("obco.dev/finalizer"))
				Expect(bao("read", "-namespace="+scope.namespace, "-field=type", mount+"/keys/"+name)).To(Equal("aes256-gcm96"))
				if outcome == "approve" {
					mustRun("kubectl", "-n", lifecycleNamespace, "annotate", keys, name, "obco.dev/allow-destructive-delete=true")
				} else {
					mustRun("kubectl", "-n", lifecycleNamespace, "patch", keys, name, "--type=merge", "-p", `{"spec":{"deletionPolicy":"Orphan"}}`)
				}
				mustRun("kubectl", "-n", lifecycleNamespace, "wait", "--for=delete", keys+"/"+name, "--timeout=3m")
				if outcome == "approve" {
					Expect(baoAbsent(scope.namespace, mount+"/keys/"+name)).To(Succeed())
				} else {
					Expect(bao("read", "-namespace="+scope.namespace, "-field=type", mount+"/keys/"+name)).To(Equal("aes256-gcm96"))
				}
			}
			lifecycleDelete("secretsmounts.sys.obco.dev", mountName)
		}
		lifecycleDelete(openbaoNamespaceResource, child)
	})

	It("requires explicit adoption when a deleted resource is recreated over its orphan", func() {
		const child = "e2e-lifecycle-adoption"
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", lifecycleNamespace, child, "", "Delete", nil, true)
		lifecycleReady(lifecycleNamespace, openbaoNamespaceResource, child)
		for _, scope := range []struct{ name, namespace string }{{"root", ""}, {"child", child}} {
			name := "e2e-lifecycle-adopt-" + scope.name
			lifecyclePolicy(lifecycleNamespace, name, scope.namespace, "Orphan")
			original := bao("read", "-namespace="+scope.namespace, "-field=policy", "sys/policies/acl/"+name)
			lifecycleDelete(policyResource, name)
			lifecycleManaged("sys.obco.dev/v1alpha1", "ACLPolicy", lifecycleNamespace, name, scope.namespace, "Delete", map[string]any{"policy": `path "secret/data/lifecycle" { capabilities = ["read", "list"] }`}, false)
			Eventually(conditionField).WithArguments(lifecycleNamespace, policyResource, name, "Synced", "reason").Should(Equal("Conflict"))
			Expect(mustRun("kubectl", "-n", lifecycleNamespace, "get", policyResource, name, "-o", "jsonpath={.status.acquired}")).To(BeEmpty())
			Expect(bao("read", "-namespace="+scope.namespace, "-field=policy", "sys/policies/acl/"+name)).To(Equal(original))
			mustRun("kubectl", "-n", lifecycleNamespace, "patch", policyResource, name, "--type=merge", "-p", `{"spec":{"creationPolicy":"Adopt"}}`)
			lifecycleReady(lifecycleNamespace, policyResource, name)
			Expect(mustRun("kubectl", "-n", lifecycleNamespace, "get", policyResource, name, "-o", "jsonpath={.status.acquired}")).To(Equal("Adopted"))
			Expect(bao("read", "-namespace="+scope.namespace, "-field=policy", "sys/policies/acl/"+name)).To(ContainSubstring(`"list"`))
			lifecycleDelete(policyResource, name)
			Expect(baoAbsent(scope.namespace, "sys/policies/acl/"+name)).To(Succeed())
		}
		lifecycleDelete(openbaoNamespaceResource, child)
	})

	It("cleans up marked children after a secrets mount disappears and restores only their configuration", func() {
		const child = "e2e-lifecycle-kv-namespace"
		const mount = "e2e-lifecycle-kv"
		const metadata = "kvsecretmetadata.secrets.obco.dev"
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", lifecycleNamespace, child, "", "Delete", nil, true)
		lifecycleReady(lifecycleNamespace, openbaoNamespaceResource, child)
		for _, scope := range []struct{ name, namespace string }{{"root", ""}, {"child", child}} {
			mountName := mount + "-" + scope.name
			createMount := func() {
				lifecycleManaged("sys.obco.dev/v1alpha1", "SecretsMount", lifecycleNamespace, mountName, scope.namespace, "Delete", map[string]any{"path": mount, "type": "kv-v2"}, true)
				lifecycleReady(lifecycleNamespace, "secretsmounts.sys.obco.dev", mountName)
			}
			createMount()
			for _, action := range []string{"recover", "delete"} {
				name := "e2e-lifecycle-metadata-" + scope.name + "-" + action
				lifecycleManaged("secrets.obco.dev/v1alpha1", "KVSecretMetadata", lifecycleNamespace, name, scope.namespace, "Delete", map[string]any{"mountPath": mount, "path": action, "maxVersions": 3}, true)
				lifecycleReady(lifecycleNamespace, metadata, name)
			}
			bao("kv", "put", "-namespace="+scope.namespace, "-mount="+mount, "recover", "value=lifecycle-fixture")
			Expect(bao("kv", "get", "-namespace="+scope.namespace, "-mount="+mount, "-field=value", "recover")).To(Equal("lifecycle-fixture"))
			lifecycleDelete("secretsmounts.sys.obco.dev", mountName)
			Expect(baoAbsent(scope.namespace, mount+"/metadata/recover")).To(Succeed())
			recoverName := "e2e-lifecycle-metadata-" + scope.name + "-recover"
			Eventually(conditionField).WithArguments(lifecycleNamespace, metadata, recoverName, "Ready", "status").Should(Equal("False"))
			lifecycleDelete(metadata, "e2e-lifecycle-metadata-"+scope.name+"-delete")
			createMount()
			lifecycleReady(lifecycleNamespace, metadata, recoverName)
			Expect(bao("read", "-namespace="+scope.namespace, "-field=max_versions", mount+"/metadata/recover")).To(Equal("3"))
			Expect(baoAbsent(scope.namespace, mount+"/metadata/delete")).To(Succeed())
			Expect(baoAbsent(scope.namespace, mount+"/data/recover")).To(Succeed())
			lifecycleDelete(metadata, recoverName)
			Expect(baoAbsent(scope.namespace, mount+"/metadata/recover")).To(Succeed())
			lifecycleDelete("secretsmounts.sys.obco.dev", mountName)
		}
		lifecycleDelete(openbaoNamespaceResource, child)
	})

	It("deletes a Kubernetes namespace while retaining its orphaned OpenBao namespace and guarded key", func() {
		const ns = "e2e-lifecycle-disposable"
		lifecycleNamespaceCreate(ns)
		lifecycleManaged("sys.obco.dev/v1alpha1", "BaoNamespace", ns, ns, "", "Orphan", nil, false)
		lifecycleReady(ns, openbaoNamespaceResource, ns)
		lifecycleManaged("sys.obco.dev/v1alpha1", "SecretsMount", ns, "transit", ns, "Orphan", map[string]any{"path": "transit", "type": "transit"}, false)
		lifecycleReady(ns, "secretsmounts.sys.obco.dev", "transit")
		lifecycleManaged("secrets.obco.dev/v1alpha1", "TransitKey", ns, "guarded", ns, "Delete", map[string]any{"mountPath": "transit", "deletionAllowed": true}, false)
		lifecycleReady(ns, "transitkeys.secrets.obco.dev", "guarded")
		lifecyclePolicy(ns, "orphaned", ns, "Orphan")
		lifecyclePolicy(ns, "deleted", ns, "Delete")
		mustRun("kubectl", "delete", "namespace", ns, "--wait", "--timeout=3m")
		Expect(bao("read", "-namespace="+ns, "-field=policy", "sys/policies/acl/orphaned")).To(ContainSubstring("capabilities"))
		Expect(baoAbsent(ns, "sys/policies/acl/deleted")).To(Succeed())
		Expect(bao("read", "-namespace="+ns, "-field=type", "transit/keys/guarded")).To(Equal("aes256-gcm96"))
		Expect(bao("read", "-field=path", "sys/namespaces/"+ns)).To(Equal(ns + "/"))
	})
})

func lifecycleNamespaceCreate(name string) {
	raw, err := json.Marshal(map[string]any{"apiVersion": "v1", "kind": "Namespace", "metadata": map[string]any{"name": name, "labels": map[string]string{"e2e.obco.dev/lifecycle": "true"}}})
	Expect(err).NotTo(HaveOccurred())
	mustRunStdin(string(raw), "apply", "-f", "-")
}

func lifecycleApply(apiVersion, kind, namespace, name string, spec map[string]any, destructive bool) {
	metadata := map[string]any{"name": name}
	if namespace != "" {
		metadata["namespace"] = namespace
	}
	if destructive {
		metadata["annotations"] = map[string]string{"obco.dev/allow-destructive-delete": "true"}
	}
	raw, err := json.Marshal(map[string]any{"apiVersion": apiVersion, "kind": kind, "metadata": metadata, "spec": spec})
	Expect(err).NotTo(HaveOccurred())
	mustRunStdin(string(raw), "apply", "-f", "-")
}

func lifecycleManaged(apiVersion, kind, namespace, name, remoteNamespace, deletion string, fields map[string]any, destructive bool) {
	spec := map[string]any{"connectionRef": map[string]string{"kind": "ClusterBaoConnection", "name": lifecycleNamespace}, "deletionPolicy": deletion}
	if remoteNamespace != "" {
		spec["openbaoNamespace"] = remoteNamespace
	}
	maps.Copy(spec, fields)
	lifecycleApply(apiVersion, kind, namespace, name, spec, destructive)
}

func lifecyclePolicy(namespace, name, remoteNamespace, deletion string) {
	lifecycleManaged("sys.obco.dev/v1alpha1", "ACLPolicy", namespace, name, remoteNamespace, deletion, map[string]any{"policy": `path "secret/data/lifecycle" { capabilities = ["read"] }`}, false)
	lifecycleReady(namespace, policyResource, name)
}

func lifecycleReady(namespace, resource, name string) {
	Eventually(conditionField).WithArguments(namespace, resource, name, "Ready", "status").Should(Equal("True"), fmt.Sprintf("%s %s/%s", resource, namespace, name))
}

func lifecycleDelete(resource, name string) {
	mustRun("kubectl", "-n", lifecycleNamespace, "delete", resource, name, "--wait", "--timeout=3m")
}
