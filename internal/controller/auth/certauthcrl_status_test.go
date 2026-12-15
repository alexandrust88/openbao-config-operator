package auth

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/pem"
	"errors"
	"math/big"
	"reflect"
	"testing"
	"time"

	authv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/auth/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
)

type crlWriteClient struct {
	openbao.Client
	err     error
	path    string
	payload engine.Payload
}

func (c *crlWriteClient) Write(_ context.Context, path string, payload map[string]any) (map[string]any, error) {
	c.path, c.payload = path, payload
	return nil, c.err
}

func TestCertAuthCRLPublicAcknowledgement(t *testing.T) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "test CA"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
		KeyUsage: x509.KeyUsageCertSign | x509.KeyUsageCRLSign, IsCA: true, BasicConstraintsValid: true}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	ca, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	der, err = x509.CreateRevocationList(rand.Reader, &x509.RevocationList{Number: big.NewInt(42),
		ThisUpdate: time.Now().Add(-time.Minute), NextUpdate: time.Now().Add(time.Hour)}, ca, key)
	if err != nil {
		t.Fatal(err)
	}
	input := string(pem.EncodeToMemory(&pem.Block{Type: "X509 CRL", Bytes: der}))
	obj := &authv1alpha1.CertAuthCRL{ObjectMeta: metav1.ObjectMeta{Name: "team", Generation: 3}}
	a := CertAuthCRLAdapter{}
	c := &crlWriteClient{}
	payload := engine.Payload{"crl": input}
	if _, err := a.Write(context.Background(), c, obj, payload, true); err != nil {
		t.Fatal(err)
	}
	digest := sha256.Sum256(der)
	if obj.Status.AppliedCRLNumber != "42" || obj.Status.AppliedCRLGeneration != 3 ||
		obj.Status.AppliedCRLSHA256 != hex.EncodeToString(digest[:]) {
		t.Fatalf("unexpected acknowledgement: %+v", obj.Status)
	}
	if c.path != "auth/cert/crls/team" || !reflect.DeepEqual(c.payload, payload) {
		t.Fatal("write changed the endpoint or input")
	}
	prior := obj.Status
	obj.Generation = 4
	c.err = errors.New("permission denied")
	if _, err := a.Write(context.Background(), c, obj, engine.Payload{"url": "https://ca.example.test/crl"}, false); !errors.Is(err, c.err) {
		t.Fatal("write error not preserved")
	}
	if !reflect.DeepEqual(prior, obj.Status) {
		t.Fatal("failed write acknowledged new input")
	}
	reader := &certCRLReadClient{path: "auth/cert/crls/team", data: map[string]any{"serials": []any{}}}
	if _, found, err := a.Observe(context.Background(), reader, obj); err != nil || !found {
		t.Fatalf("observe: %v %v", found, err)
	}
	if !reflect.DeepEqual(prior, obj.Status) {
		t.Fatal("observation advanced input acknowledgement")
	}
	c.err = nil
	if _, err := a.Write(context.Background(), c, obj, engine.Payload{"url": "https://ca.example.test/crl"}, false); err != nil {
		t.Fatal(err)
	}
	if obj.Status.AppliedCRLSHA256 != "" || obj.Status.AppliedCRLNumber != "" || obj.Status.AppliedCRLGeneration != 0 {
		t.Fatal("URL write retained PEM evidence")
	}
}
