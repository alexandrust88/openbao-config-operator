package engine

import (
	"bytes"
	"context"
	"crypto/x509"
	"encoding/pem"
	"fmt"

	corev1 "k8s.io/api/core/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"

	common "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
)

// ResolveCertificate reads a same-namespace CA bundle. Inline values retain their original semantics.
func ResolveCertificate(ctx context.Context, r Resolver, ns, inline string, from *common.CACertificateSource) (string, error) {
	if from == nil {
		return inline, nil
	}
	if inline != "" || (from.ConfigMapKeyRef == nil) == (from.SecretKeyRef == nil) {
		return "", fmt.Errorf("select one CA certificate source: %w", ErrInvalidSpec)
	}
	var data []byte
	if ref := from.ConfigMapKeyRef; ref != nil {
		var cm corev1.ConfigMap
		if err := r.Object(ctx, client.ObjectKey{Namespace: ns, Name: ref.Name}, &cm); err != nil {
			return "", err
		}
		if text, ok := cm.Data[ref.Key]; ok {
			data = []byte(text)
		} else {
			data = cm.BinaryData[ref.Key]
		}
	} else {
		value, err := r.SecretValue(ctx, ns, *from.SecretKeyRef)
		if err != nil {
			return "", err
		}
		data = value
	}
	// OpenBao returns this field on read. Never forward private keys or unrelated Secret data.
	if !certificateBundle(data) {
		return "", fmt.Errorf("referenced CA key must contain only PEM certificates (1-65536 bytes): %w", ErrReferenceNotReady)
	}
	return string(data), nil
}

func certificateBundle(data []byte) bool {
	if len(data) > 65536 {
		return false
	}
	rest := bytes.TrimSpace(data)
	if len(rest) == 0 {
		return false
	}
	for len(rest) > 0 {
		block, tail := pem.Decode(rest)
		if block == nil || block.Type != "CERTIFICATE" || len(block.Headers) != 0 {
			return false
		}
		if !bytes.HasPrefix(rest, []byte("-----BEGIN CERTIFICATE-----")) ||
			bytes.Count(rest[:len(rest)-len(tail)], []byte("-----BEGIN ")) != 1 {
			return false
		}
		if _, err := x509.ParseCertificate(block.Bytes); err != nil {
			return false
		}
		rest = bytes.TrimSpace(tail)
	}
	return true
}
