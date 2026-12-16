package engine

import (
	"context"
	"encoding/pem"
	"errors"
	"net/http/httptest"
	"testing"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"

	common "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
)

func TestCertificateSources(t *testing.T) {
	server := httptest.NewTLSServer(nil)
	defer server.Close()
	cert := string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw}))
	meta := metav1.ObjectMeta{Name: "bundle", Namespace: "team"}
	r := NewResolver(fake.NewClientBuilder().WithObjects(
		&corev1.ConfigMap{ObjectMeta: meta, Data: map[string]string{"ca.crt": cert}, BinaryData: map[string][]byte{"bundle": []byte(cert + cert)}},
		&corev1.Secret{ObjectMeta: meta, Data: map[string][]byte{"ca.crt": []byte(cert), "bad": []byte(cert + "private material")}},
	).Build())
	cm := &common.CACertificateSource{ConfigMapKeyRef: &common.ConfigMapKeySelector{Name: "bundle", Key: "ca.crt"}}
	secret := &common.CACertificateSource{SecretKeyRef: &common.SecretKeySelector{Name: "bundle", Key: "ca.crt"}}
	for _, tc := range []struct {
		name, ns, inline string
		source           *common.CACertificateSource
		want             string
		err              error
	}{
		{"inline", "team", cert, nil, cert, nil},
		{"pod-default", "team", "", nil, "", nil},
		{"configmap", "team", "", cm, cert, nil},
		{"binary", "team", "", &common.CACertificateSource{ConfigMapKeyRef: &common.ConfigMapKeySelector{Name: "bundle", Key: "bundle"}}, cert + cert, nil},
		{"secret", "team", "", secret, cert, nil},
		{"wrong namespace", "other", "", cm, "", ErrReferenceNotReady},
		{"unknown key", "team", "", &common.CACertificateSource{ConfigMapKeyRef: &common.ConfigMapKeySelector{Name: "bundle", Key: "missing"}}, "", ErrReferenceNotReady},
		{"ambiguous", "team", cert, secret, "", ErrInvalidSpec},
		{"multiple", "team", "", &common.CACertificateSource{ConfigMapKeyRef: cm.ConfigMapKeyRef, SecretKeyRef: secret.SecretKeyRef}, "", ErrInvalidSpec},
		{"mixed data", "team", "", &common.CACertificateSource{SecretKeyRef: &common.SecretKeySelector{Name: "bundle", Key: "bad"}}, "", ErrReferenceNotReady},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, err := ResolveCertificate(context.Background(), r, tc.ns, tc.inline, tc.source)
			if got != tc.want || !errors.Is(err, tc.err) {
				t.Fatalf("unexpected certificate resolution (error %v)", err)
			}
		})
	}
}
