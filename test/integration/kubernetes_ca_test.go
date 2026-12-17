//go:build integration

package integration

import (
	"context"
	"errors"
	"testing"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

// Match the manager in cmd/main.go so a metadata event cannot race a second, typed cache.
func liveInputClientOptions() client.Options {
	return client.Options{Cache: &client.CacheOptions{DisableFor: []client.Object{&corev1.Secret{}, &corev1.ConfigMap{}}}}
}

func testKubernetesCARotation(ctx context.Context, t *testing.T, e env,
	config func(t *testing.T, mount string, from *commonv1alpha1.CACertificateSource) (engine.Object, string),
) {
	const key = "cluster-ca.pem"
	oldCA, _ := builtinAuthPEMs(t)
	newCA, _ := builtinAuthPEMs(t)
	for _, source := range []string{"configmap", "secret"} {
		t.Run(source, func(t *testing.T) {
			mount := "itest-ca-" + source
			from := &commonv1alpha1.CACertificateSource{}
			var rotate func(string)
			if source == "configmap" {
				cm := &corev1.ConfigMap{
					ObjectMeta: metav1.ObjectMeta{Name: mount, Namespace: namespace},
					Data:       map[string]string{key: oldCA},
				}
				mustCreate(ctx, t, e.k8s, cm)
				from.ConfigMapKeyRef = &commonv1alpha1.ConfigMapKeySelector{Name: cm.Name, Key: key}
				rotate = func(bundle string) {
					cm.Data = nil
					cm.BinaryData = map[string][]byte{key: []byte(bundle)}
					if err := e.k8s.Update(ctx, cm); err != nil {
						t.Fatal(err)
					}
				}
			} else {
				secret := secCredSecret(ctx, t, e, mount, key, oldCA)
				from.SecretKeyRef = &commonv1alpha1.SecretKeySelector{Name: secret.Name, Key: key}
				rotate = func(bundle string) { secCredRotate(ctx, t, e, secret, key, bundle) }
			}

			cfg, path := config(t, mount, from)
			// A drift poll must not mask a missing ConfigMap or Secret watch.
			cfg.GetResourceSpec().DriftDetection = commonv1alpha1.DriftDetectionDisabled
			mustCreate(ctx, t, e.k8s, cfg)
			check := func(step, bundle string) {
				waitFor(t, step, func() error {
					if err := expectReady(ctx, e.k8s, cfg); err != nil {
						return err
					}
					data, err := e.bao.Read(ctx, path)
					if err != nil {
						return err
					}
					if data["kubernetes_ca_cert"] != bundle {
						return errors.New("OpenBao has not stored the expected CA bundle")
					}
					return nil
				})
			}
			check("initial CA", oldCA)
			rotate(oldCA + newCA)
			check("overlapping CAs", oldCA+newCA)
			rotate(newCA)
			check("old CA removed", newCA)
		})
	}
}
