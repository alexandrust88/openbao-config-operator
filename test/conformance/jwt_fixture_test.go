package conformance

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/pem"
	"testing"

	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
)

func jwtKeyFixture(t *testing.T, kind string, docs, generated []*unstructured.Unstructured) ([]*unstructured.Unstructured, []*unstructured.Unstructured) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKIXPublicKey(&key.PublicKey)
	if err != nil {
		t.Fatal(err)
	}
	publicKey := string(pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der}))
	var local, other []*unstructured.Unstructured
	for _, doc := range docs {
		_, found, err := unstructured.NestedSlice(doc.Object, "spec", "jwtValidationPubkeys")
		if err != nil {
			t.Fatal(err)
		}
		if doc.GetKind() != kind || !found {
			other = append(other, doc)
			continue
		}
		if err := unstructured.SetNestedStringSlice(doc.Object, []string{publicKey}, "spec", "jwtValidationPubkeys"); err != nil {
			t.Fatal(err)
		}
		local = append(local, doc)
	}
	if len(local) == 0 {
		t.Fatal("JWTAuthConfig needs a local public-key fixture")
	}
	// External providers supply optional-field candidates but cannot be live fixtures in this offline suite.
	docs = local
	var candidates []*unstructured.Unstructured
	for _, doc := range other {
		if doc.GetKind() == kind {
			candidates = append(candidates, doc)
		} else {
			docs = append(docs, doc)
		}
	}
	return docs, append(candidates, generated...)
}

func TestJWTKeyFixturePreservesOfflineAndOptionalCandidates(t *testing.T) {
	makeDoc := func(kind string, spec map[string]any) *unstructured.Unstructured {
		return &unstructured.Unstructured{Object: map[string]any{"kind": kind, "spec": spec}}
	}
	offline := makeDoc("JWTAuthConfig", map[string]any{"jwtValidationPubkeys": []any{"placeholder"}})
	external := makeDoc("JWTAuthConfig", map[string]any{"oidcDiscoveryURL": "https://idp.example/", "oidcClientID": "handwritten-client"})
	generated := makeDoc("JWTAuthConfig", map[string]any{"oidcClientID": "generated-placeholder"})
	prerequisite := makeDoc("AuthMount", map[string]any{"type": "jwt"})
	docs, candidates := jwtKeyFixture(t, "JWTAuthConfig", []*unstructured.Unstructured{external, prerequisite, offline}, []*unstructured.Unstructured{generated})
	if len(docs) != 2 || docs[0] != offline {
		t.Fatal("live fixtures include an external provider or lost the offline source")
	}
	if len(docs) != 2 || docs[1] != prerequisite {
		t.Fatal("lost non-JWT prerequisite")
	}
	keys, found, err := unstructured.NestedStringSlice(offline.Object, "spec", "jwtValidationPubkeys")
	if err != nil || !found || len(keys) != 1 {
		t.Fatalf("invalid public-key fixture: %v", err)
	}
	block, rest := pem.Decode([]byte(keys[0]))
	if block == nil || block.Type != "PUBLIC KEY" || len(rest) != 0 {
		t.Fatal("fixture is not one PEM public key")
	}
	key, err := x509.ParsePKIXPublicKey(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := key.(*ecdsa.PublicKey); !ok {
		t.Fatalf("unexpected public key type %T", key)
	}
	for field, expected := range map[string]string{"oidcDiscoveryURL": "https://idp.example/", "oidcClientID": "handwritten-client"} {
		got, ok, err := unstructured.NestedString(candidates[0].Object, "spec", field)
		if err != nil || !ok || got != expected {
			t.Fatalf("%s candidate = %v, want %s", field, got, expected)
		}
	}
	if len(candidates) != 2 || candidates[1] != generated {
		t.Fatal("lost generated fallback candidate")
	}
}
