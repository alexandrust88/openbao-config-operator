//go:build integration

package integration

import (
	"bytes"
	"context"
	"crypto/x509"
	"encoding/base64"
	"encoding/pem"
	"testing"
	"time"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestIntegrationExternalKeys(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	baoBin, _ := secretsPrerequisites(t, repoRoot(t))
	providerAddress := startBao(t, baoBin)
	provider, err := openbao.NewPool().Client(ctx, "external-keys-provider", openbao.Config{
		Address: providerAddress,
		Timeout: 10 * time.Second,
		Auth:    openbao.TokenAuth{CredentialKey: "external-keys-provider", Token: func(context.Context) (string, error) { return rootToken, nil }},
	})
	if err != nil {
		t.Fatal(err)
	}
	mustWrite(ctx, t, provider, "sys/mounts/kms", map[string]any{"type": "transit"})
	mustWrite(ctx, t, provider, "kms/keys/signing", map[string]any{"type": "ecdsa-p256"})
	mustWrite(ctx, t, provider, "kms/keys/symmetric", map[string]any{"type": "aes256-gcm96"})
	remoteKey, err := provider.Read(ctx, "kms/keys/signing")
	if err != nil {
		t.Fatal(err)
	}
	versions, ok := remoteKey["keys"].(map[string]any)
	if !ok {
		t.Fatal("provider key has no public versions")
	}
	version, ok := versions["1"].(map[string]any)
	if !ok {
		t.Fatal("provider key has no first public version")
	}
	publicPEM, ok := version["public_key"].(string)
	if !ok {
		t.Fatal("provider key has no public key")
	}
	publicBlock, _ := pem.Decode([]byte(publicPEM))
	if publicBlock == nil {
		t.Fatal("provider public key is not PEM")
	}

	t.Run("pki", func(t *testing.T) {
		e := pkiSetup(ctx, t)
		mustWrite(ctx, t, e.bao, "sys/namespaces/external-tenant", nil)
		for _, mode := range []struct{ name, namespace string }{{"root", ""}, {"child", "external-tenant"}} {
			t.Run(mode.name, func(t *testing.T) {
				consumer := e.bao.WithNamespace(mode.namespace)
				externalKeyConfig(ctx, t, consumer, providerAddress, "signing", "pki-key", "pki-issuer")
				for _, mount := range []string{"pki-key", "pki-issuer"} {
					mustWrite(ctx, t, consumer, "sys/mounts/"+mount, map[string]any{"type": "pki"})
				}
				spec := secretsResourceSpec(commonv1alpha1.DeletionPolicyDelete)
				spec.Namespace = mode.namespace
				key := &secretsv1alpha1.PKIKey{
					ObjectMeta: metav1.ObjectMeta{Name: "external-key-" + mode.name, Namespace: namespace, Annotations: secretsAllowDestructiveDelete},
					Spec:       secretsv1alpha1.PKIKeySpec{ResourceSpec: spec, MountPath: "pki-key", Type: secretsv1alpha1.PKIKeyCreationKMS, ExternalKeyRef: "local-kms:signing"},
				}
				mustCreate(ctx, t, e.k8s, key)
				waitFor(t, "external PKI key ready", func() error { return expectReady(ctx, e.k8s, key) })
				if err := pkiExpectFields(ctx, consumer, "pki-key/key/"+key.Status.ID, map[string]any{"key_id": key.Status.ID, "key_name": key.Name, "key_type": "external-key"}); err != nil {
					t.Fatal(err)
				}

				issuer := &secretsv1alpha1.PKIIssuer{
					ObjectMeta: metav1.ObjectMeta{Name: "external-issuer-" + mode.name, Namespace: namespace, Annotations: secretsAllowDestructiveDelete},
					Spec: secretsv1alpha1.PKIIssuerSpec{
						ResourceSpec: spec, MountPath: "pki-issuer", Type: secretsv1alpha1.PKIIssuerTypeRoot,
						Key:         &secretsv1alpha1.PKIIssuerKey{Source: secretsv1alpha1.PKIKeySourceKMS, ExternalKeyRef: "local-kms:signing"},
						Certificate: secretsv1alpha1.PKIIssuerCertificate{CommonName: "External Root " + mode.name, TTL: &metav1.Duration{Duration: time.Hour}},
					},
				}
				mustCreate(ctx, t, e.k8s, issuer)
				waitFor(t, "external PKI issuer ready", func() error { return expectReady(ctx, e.k8s, issuer) })
				issuerData, err := consumer.Read(ctx, "pki-issuer/issuer/"+issuer.Status.ID)
				if err != nil {
					t.Fatal(err)
				}
				ca := externalKeyCertificate(t, issuerData["certificate"])
				if err := ca.CheckSignatureFrom(ca); err != nil {
					t.Fatalf("external issuer self-signature: %v", err)
				}
				if !bytes.Equal(ca.RawSubjectPublicKeyInfo, publicBlock.Bytes) {
					t.Fatal("issuer did not use the external provider's public key")
				}
				mustWrite(ctx, t, consumer, "pki-issuer/roles/leaf", map[string]any{"allowed_domains": []string{"example.test"}, "allow_subdomains": true})
				issued := externalKeyWrite(ctx, t, consumer, "pki-issuer/issue/leaf", map[string]any{"common_name": "app.example.test", "ttl": "5m"})
				leaf := externalKeyCertificate(t, issued["certificate"])
				if err := leaf.CheckSignatureFrom(ca); err != nil {
					t.Fatalf("external issuer leaf signature: %v", err)
				}
				if err := leaf.VerifyHostname("app.example.test"); err != nil {
					t.Fatal(err)
				}
				if err := e.k8s.Delete(ctx, issuer); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "external issuer deleted", func() error { return expectGone(ctx, e.k8s, issuer) })
				if err := pkiExpectMissing(ctx, consumer, "pki-issuer/issuer/"+issuer.Status.ID); err != nil {
					t.Fatal(err)
				}
				if err := e.k8s.Delete(ctx, key); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "external key CR deleted", func() error { return expectGone(ctx, e.k8s, key) })
				if err := pkiExpectMissing(ctx, consumer, "pki-key/key/"+key.Status.ID); err != nil {
					t.Fatal(err)
				}
				if _, err := provider.Read(ctx, "kms/keys/signing"); err != nil {
					t.Fatalf("deleting consumer resources removed the provider key: %v", err)
				}
			})
		}
	})

	t.Run("transit", func(t *testing.T) {
		e := secretsEnginesSetup(ctx, t)
		mustWrite(ctx, t, e.bao, "sys/namespaces/external-tenant", nil)
		for _, mode := range []struct{ name, namespace string }{{"root", ""}, {"child", "external-tenant"}} {
			t.Run(mode.name, func(t *testing.T) {
				consumer := e.bao.WithNamespace(mode.namespace)
				externalKeyConfig(ctx, t, consumer, providerAddress, "symmetric", "external-transit")
				mustWrite(ctx, t, consumer, "sys/mounts/external-transit", map[string]any{"type": "transit"})
				spec := secretsResourceSpec(commonv1alpha1.DeletionPolicyDelete)
				spec.Namespace = mode.namespace
				key := &secretsv1alpha1.TransitKey{
					ObjectMeta: metav1.ObjectMeta{Name: "external-transit-" + mode.name, Namespace: namespace, Annotations: secretsAllowDestructiveDelete},
					Spec:       secretsv1alpha1.TransitKeySpec{ResourceSpec: spec, MountPath: "external-transit", Type: "external-key", ExternalKeyRef: "local-kms:symmetric", DeletionAllowed: new(true)},
				}
				mustCreate(ctx, t, e.k8s, key)
				waitFor(t, "external Transit key ready", func() error { return expectReady(ctx, e.k8s, key) })
				plaintext := base64.StdEncoding.EncodeToString([]byte("external-key regression " + mode.name))
				fromConsumer := externalKeyWrite(ctx, t, consumer, "external-transit/encrypt/"+key.Name, map[string]any{"plaintext": plaintext})
				atProvider := externalKeyWrite(ctx, t, provider, "kms/decrypt/symmetric", map[string]any{"ciphertext": fromConsumer["ciphertext"]})
				if atProvider["plaintext"] != plaintext {
					t.Fatal("provider could not decrypt consumer ciphertext")
				}
				fromProvider := externalKeyWrite(ctx, t, provider, "kms/encrypt/symmetric", map[string]any{"plaintext": plaintext})
				atConsumer := externalKeyWrite(ctx, t, consumer, "external-transit/decrypt/"+key.Name, map[string]any{"ciphertext": fromProvider["ciphertext"]})
				if atConsumer["plaintext"] != plaintext {
					t.Fatal("consumer could not decrypt provider ciphertext")
				}
				if err := e.k8s.Delete(ctx, key); err != nil {
					t.Fatal(err)
				}
				waitFor(t, "external Transit key deleted", func() error { return expectGone(ctx, e.k8s, key) })
				if err := expectAbsent(ctx, consumer, "external-transit/keys/"+key.Name); err != nil {
					t.Fatal(err)
				}
				retained := externalKeyWrite(ctx, t, provider, "kms/decrypt/symmetric", map[string]any{"ciphertext": fromConsumer["ciphertext"]})
				if retained["plaintext"] != plaintext {
					t.Fatal("deleting the consumer key damaged provider ciphertext")
				}
			})
		}
	})
}

func externalKeyConfig(ctx context.Context, t *testing.T, consumer openbao.Client, address, key string, mounts ...string) {
	t.Helper()
	mustWrite(ctx, t, consumer, "sys/external-keys/configs/local-kms", map[string]any{"plugin": "transit", "address": address, "mount_path": "kms", "token": rootToken})
	path := "sys/external-keys/configs/local-kms/keys/" + key
	mustWrite(ctx, t, consumer, path, map[string]any{"name": key, "version": 1})
	for _, mount := range mounts {
		mustWrite(ctx, t, consumer, path+"/grants/"+mount, nil)
	}
}

func externalKeyWrite(ctx context.Context, t *testing.T, bao openbao.Client, path string, payload map[string]any) map[string]any {
	t.Helper()
	result, err := bao.Write(ctx, path, payload)
	if err != nil {
		t.Fatalf("%s: %v", path, err)
	}
	return result
}

func externalKeyCertificate(t *testing.T, value any) *x509.Certificate {
	t.Helper()
	certificate, _ := value.(string)
	block, _ := pem.Decode([]byte(certificate))
	if block == nil {
		t.Fatal("certificate response is not PEM")
	}
	parsed, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	return parsed
}
