//go:build e2e

package e2e

import (
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"maps"
	"strings"

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"
)

const externalKeyNamespace = "e2e-external-keys"
const externalKeyBackend = "e2e-external-backend"
const externalKeyChild = "e2e-external-child"
const externalKeyTransit = "e2e-external-transit"
const externalKeyPKI = "e2e-external-pki"

var _ = Describe("external key provider regression", Ordered, func() {
	AfterEach(dumpDiagnosticsOnFailure)
	BeforeAll(func() {
		mustRunStdin(`{"apiVersion":"v1","kind":"Namespace","metadata":{"name":"`+externalKeyNamespace+`","labels":{"e2e.obco.dev/external-keys":"true"}}}`, "apply", "-f", "-")
		lifecycleApply("core.obco.dev/v1alpha1", "BaoServer", "", externalKeyNamespace, map[string]any{
			"address":           baoActiveAddress,
			"caBundle":          map[string]any{"configMapRef": map[string]any{"name": "openbao-ca", "namespace": openbaoNamespace, "key": "ca.crt"}},
			"allowedNamespaces": map[string]any{"matchLabels": map[string]string{"kubernetes.io/metadata.name": externalKeyNamespace}},
		}, false)
		lifecycleApply("core.obco.dev/v1alpha1", "ClusterBaoConnection", "", externalKeyNamespace, map[string]any{
			"serverRef":         map[string]string{"name": externalKeyNamespace},
			"auth":              map[string]any{"kubernetes": map[string]any{"role": "openbao-config-operator", "injectedIdentity": map[string]any{}}},
			"allowedNamespaces": map[string]any{"matchLabels": map[string]string{"kubernetes.io/metadata.name": externalKeyNamespace}},
		}, false)
		mustRun("kubectl", "wait", "--for=condition=Ready", "--timeout=3m", "clusterbaoconnections.core.obco.dev/"+externalKeyNamespace)
		bao("namespace", "create", externalKeyChild)
		bao("secrets", "enable", "-path="+externalKeyBackend, "transit")
		bao("write", externalKeyBackend+"/keys/aes", "type=aes256-gcm96")
		bao("write", externalKeyBackend+"/keys/signing", "type=ecdsa-p256")
	})
	AfterAll(func() {
		for _, resource := range []string{"transitkeys.secrets.obco.dev", "pkiissuers.secrets.obco.dev", "pkikeys.secrets.obco.dev"} {
			runBestEffort("kubectl", "-n", externalKeyNamespace, "delete", resource, "--all", "--ignore-not-found", "--wait", "--timeout=3m")
		}
		for _, ns := range []string{"", externalKeyChild} {
			for _, mount := range []string{externalKeyTransit, externalKeyPKI} {
				runBestEffort("kubectl", baoArgs("secrets", "disable", "-namespace="+ns, mount)...)
			}
			runBestEffort("kubectl", baoArgs("delete", "-namespace="+ns, "sys/external-keys/configs/e2e-transit")...)
		}
		runBestEffort("kubectl", baoArgs("namespace", "delete", externalKeyChild)...)
		runBestEffort("kubectl", baoArgs("secrets", "disable", externalKeyBackend)...)
		runBestEffort("kubectl", "delete", "namespace", externalKeyNamespace, "--ignore-not-found", "--wait", "--timeout=3m")
		runBestEffort("kubectl", "delete", "clusterbaoconnections.core.obco.dev", externalKeyNamespace, "--ignore-not-found")
		runBestEffort("kubectl", "delete", serverResource, externalKeyNamespace, "--ignore-not-found")
	})

	It("uses external transit and PKI keys in root and child namespaces without deleting provider keys", func() {
		ca := mustRun("kubectl", "-n", openbaoNamespace, "get", "configmap", "openbao-ca", "-o", "jsonpath={.data.ca\\.crt}")
		var provider struct {
			Data struct {
				Keys map[string]struct {
					PublicKey string `json:"public_key"`
				} `json:"keys"`
			} `json:"data"`
		}
		Expect(json.Unmarshal([]byte(bao("read", "-format=json", externalKeyBackend+"/keys/signing")), &provider)).To(Succeed())
		providerPublic, _ := pem.Decode([]byte(provider.Data.Keys["1"].PublicKey))
		Expect(providerPublic).NotTo(BeNil())
		for _, ns := range []string{"", externalKeyChild} {
			scope := "root"
			if ns != "" {
				scope = "child"
			}
			bao("secrets", "enable", "-namespace="+ns, "-path="+externalKeyTransit, "transit")
			bao("secrets", "enable", "-namespace="+ns, "-path="+externalKeyPKI, "pki")
			// The backend is a distinct ordinary transit mount; pointing it at the consumer would recurse.
			externalKeyWrite(ns, "sys/external-keys/configs/e2e-transit", map[string]any{
				"plugin": "transit", "address": baoActiveAddress, "mount_path": externalKeyBackend,
				"token": baoToken, "namespace": "", "tls_ca_cert_bytes": ca,
			})
			for _, key := range []string{"aes", "signing"} {
				path := "sys/external-keys/configs/e2e-transit/keys/" + key
				externalKeyWrite(ns, path, map[string]any{"name": key, "version": 1})
				externalKeyWrite(ns, path+"/grants/"+externalKeyTransit, map[string]any{})
				if key == "signing" {
					externalKeyWrite(ns, path+"/grants/"+externalKeyPKI, map[string]any{})
				}
			}
			for _, key := range []string{"aes", "signing"} {
				externalKeyManaged("TransitKey", scope+"-"+key, ns, map[string]any{
					"mountPath": externalKeyTransit, "name": key, "type": "external-key", "externalKeyRef": "e2e-transit:" + key, "deletionAllowed": true,
				})
				lifecycleReady(externalKeyNamespace, "transitkeys.secrets.obco.dev", scope+"-"+key)
			}
			input := base64.StdEncoding.EncodeToString([]byte("external-key regression " + scope))
			ciphertext := strings.TrimSpace(bao("write", "-namespace="+ns, "-field=ciphertext", externalKeyTransit+"/encrypt/aes", "plaintext="+input))
			Expect(bao("write", "-namespace="+ns, "-field=plaintext", externalKeyTransit+"/decrypt/aes", "ciphertext="+ciphertext)).To(Equal(input))
			Expect(bao("write", "-field=plaintext", externalKeyBackend+"/decrypt/aes", "ciphertext="+ciphertext)).To(Equal(input))
			signature := strings.TrimSpace(bao("write", "-namespace="+ns, "-field=signature", externalKeyTransit+"/sign/signing", "input="+input))
			Expect(bao("write", "-namespace="+ns, "-field=valid", externalKeyTransit+"/verify/signing", "input="+input, "signature="+signature)).To(Equal("true"))
			Expect(bao("write", "-field=valid", externalKeyBackend+"/verify/signing", "input="+input, "signature="+signature)).To(Equal("true"))
			externalKeyManaged("PKIKey", scope+"-key", ns, map[string]any{"mountPath": externalKeyPKI, "name": "external", "type": "kms", "externalKeyRef": "e2e-transit:signing"})
			lifecycleReady(externalKeyNamespace, "pkikeys.secrets.obco.dev", scope+"-key")
			Expect(bao("read", "-namespace="+ns, "-field=key_id", externalKeyPKI+"/key/external")).NotTo(BeEmpty())
			externalKeyManaged("PKIIssuer", scope+"-issuer", ns, map[string]any{
				"mountPath": externalKeyPKI, "name": "external-root", "type": "root",
				"key":         map[string]any{"source": "kms", "externalKeyRef": "e2e-transit:signing"},
				"certificate": map[string]any{"commonName": "External Root " + scope, "ttl": "1h"},
			})
			lifecycleReady(externalKeyNamespace, "pkiissuers.secrets.obco.dev", scope+"-issuer")
			root := externalKeyCertificate(bao("read", "-namespace="+ns, "-field=certificate", externalKeyPKI+"/issuer/external-root"))
			Expect(root.RawSubjectPublicKeyInfo).To(Equal(providerPublic.Bytes))
			bao("write", "-namespace="+ns, externalKeyPKI+"/roles/external", "issuer_ref=external-root", "allowed_domains=example.test", "allow_subdomains=true", "max_ttl=15m")
			leaf := externalKeyCertificate(bao("write", "-namespace="+ns, "-field=certificate", externalKeyPKI+"/issue/external", "common_name=app.example.test", "ttl=5m"))
			roots := x509.NewCertPool()
			roots.AddCert(root)
			_, err := leaf.Verify(x509.VerifyOptions{Roots: roots, DNSName: "app.example.test"})
			Expect(err).NotTo(HaveOccurred())
			for _, object := range [][2]string{{"transitkeys.secrets.obco.dev", scope + "-aes"}, {"transitkeys.secrets.obco.dev", scope + "-signing"}, {"pkiissuers.secrets.obco.dev", scope + "-issuer"}, {"pkikeys.secrets.obco.dev", scope + "-key"}} {
				mustRun("kubectl", "-n", externalKeyNamespace, "delete", object[0], object[1], "--wait", "--timeout=3m")
			}
			Eventually(baoAbsent).WithArguments(ns, externalKeyTransit+"/keys/aes").Should(Succeed())
			Eventually(baoAbsent).WithArguments(ns, externalKeyTransit+"/keys/signing").Should(Succeed())
			for _, path := range []string{externalKeyPKI + "/issuer/external-root", externalKeyPKI + "/key/external"} {
				output, err := baoRun("read", "-namespace="+ns, path)
				Expect(err).To(HaveOccurred())
				Expect(output).To(SatisfyAny(ContainSubstring("No value found at"), ContainSubstring("unable to find PKI")))
			}
			for _, key := range []string{"aes", "signing"} {
				Expect(bao("read", "-field=name", externalKeyBackend+"/keys/"+key)).To(Equal(key))
			}
			// Deleting consumer CRs must not destroy the provider's key material.
			providerCiphertext := strings.TrimSpace(bao("write", "-field=ciphertext", externalKeyBackend+"/encrypt/aes", "plaintext="+input))
			Expect(bao("write", "-field=plaintext", externalKeyBackend+"/decrypt/aes", "ciphertext="+providerCiphertext)).To(Equal(input))
			providerSignature := strings.TrimSpace(bao("write", "-field=signature", externalKeyBackend+"/sign/signing", "input="+input))
			Expect(bao("write", "-field=valid", externalKeyBackend+"/verify/signing", "input="+input, "signature="+providerSignature)).To(Equal("true"))
		}
	})
})

func externalKeyManaged(kind, name, ns string, fields map[string]any) {
	spec := map[string]any{"connectionRef": map[string]string{"kind": "ClusterBaoConnection", "name": externalKeyNamespace}, "deletionPolicy": "Delete"}
	if ns != "" {
		spec["openbaoNamespace"] = ns
	}
	maps.Copy(spec, fields)
	lifecycleApply("secrets.obco.dev/v1alpha1", kind, externalKeyNamespace, name, spec, true)
}

func externalKeyWrite(ns, path string, payload map[string]any) {
	raw, err := json.Marshal(payload)
	Expect(err).NotTo(HaveOccurred())
	_, err = runStdin(string(raw), "kubectl", baoArgs("write", "-namespace="+ns, path, "-")...)
	// Configuration contains a credential: never include CLI response/error text in test output.
	if err != nil {
		Fail("external-key API bootstrap failed at " + path)
	}
}

func externalKeyCertificate(raw string) *x509.Certificate {
	block, _ := pem.Decode([]byte(raw))
	Expect(block).NotTo(BeNil())
	certificate, err := x509.ParseCertificate(block.Bytes)
	Expect(err).NotTo(HaveOccurred())
	return certificate
}
