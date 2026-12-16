package secrets

import (
	"errors"
	"reflect"
	"slices"
	"testing"
	"time"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestConsulRoleNarrowing(t *testing.T) {
	a := ConsulSecretsRoleAdapter{}
	obj := &secretsv1alpha1.ConsulSecretsRole{Spec: secretsv1alpha1.ConsulSecretsRoleSpec{
		MountPath: "falcon", Name: "gamma", ConsulPolicies: []string{"read", "list"}, ConsulRoles: []string{},
		ServiceIdentities: []string{"plane:dc1,dc2"}, NodeIdentities: []string{},
		ConsulNamespace: "team", Partition: "west", Local: new(false), TTL: cloudDur(5 * time.Minute), MaxTTL: cloudDur(time.Hour),
	}}
	desired, err := a.Desired(t.Context(), nil, obj)
	if err != nil {
		t.Fatal(err)
	}
	observed := engine.Payload{"consul_policies": []any{"list", "read"}, "consul_roles": []any{"admin"},
		"service_identities": []any{"plane:dc1,dc2"}, "node_identities": []any{"node:dc1"}, "consul_namespace": "team",
		"partition": "west", "local": false, "ttl": int64(300), "max_ttl": int64(3600)}
	if diff := engine.Diff(desired, observed, a.Fields()); !slices.Equal(diff, []string{"consul_roles", "node_identities"}) {
		t.Fatalf("privilege narrowing diff %v", diff)
	}
	c := &cloudFakeClient{}
	if _, err = a.Write(t.Context(), c, obj, desired, false); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"consul_policies": []string{"read", "list"}, "consul_roles": []string{}, "service_identities": []string{"plane:dc1,dc2"},
		"node_identities": []string{}, "consul_namespace": "team", "partition": "west", "local": false, "ttl": int64(300), "max_ttl": int64(3600)}
	if !reflect.DeepEqual(c.writes, []cloudWrite{{path: "falcon/roles/gamma", data: want}}) {
		t.Fatal("role update must clear both obsolete grants and preserve the tenant and lease limits")
	}
	obj.Spec.ConsulRoles = nil
	obj.Spec.NodeIdentities = nil
	desired, err = a.Desired(t.Context(), nil, obj)
	if err != nil {
		t.Fatal(err)
	}
	if diff := engine.Diff(desired, observed, a.Fields()); len(diff) != 0 {
		t.Fatalf("omitted grants caused drift %v", diff)
	}
}

func TestConsulCredentialRotation(t *testing.T) {
	a := ConsulSecretsConfigAdapter{}
	obj := &secretsv1alpha1.ConsulSecretsConfig{Spec: secretsv1alpha1.ConsulSecretsConfigSpec{
		MountPath: "falcon", Address: "consul.example.test:8501", Scheme: "https", CACert: "fixture-ca", ClientCert: "fixture-cert",
		TokenSecretRef:     commonv1alpha1.SecretKeySelector{Name: "falcon", Key: "token"},
		ClientKeySecretRef: &commonv1alpha1.SecretKeySelector{Name: "gamma", Key: "tls.key"},
	}}
	if !slices.Equal(a.SecretRefs(obj), []string{"falcon", "gamma"}) {
		t.Fatal("both credentials must be watched")
	}
	r := cloudFakeResolver{"falcon/token": "fixture-token", "gamma/tls.key": "fixture-key"}
	desired, err := a.Desired(t.Context(), r, obj)
	if err != nil {
		t.Fatal(err)
	}
	expected := engine.Payload{"address": "consul.example.test:8501", "scheme": "https", "ca_cert": "fixture-ca",
		"client_cert": "fixture-cert", "client_key": "fixture-key", "token": "fixture-token"}
	if a.Path(obj) != "falcon/config/access" || !reflect.DeepEqual(desired, expected) {
		t.Fatal("wrong access configuration")
	}
	observed := engine.Payload{"address": "consul.example.test:8501", "scheme": "https"}
	if diff := engine.Diff(desired, observed, a.Fields()); len(diff) != 0 {
		t.Fatalf("redacted fields caused drift %v", diff)
	}
	key := make([]byte, 32)
	for _, ref := range []string{"falcon/token", "gamma/tls.key"} {
		value := r[ref]
		delete(r, ref)
		if p, err := a.Desired(t.Context(), r, obj); !errors.Is(err, engine.ErrReferenceNotReady) || p != nil {
			t.Fatalf("partial credentials accepted without %s", ref)
		}
		r[ref] = "replacement"
		rotated, err := a.Desired(t.Context(), r, obj)
		if err != nil {
			t.Fatal(err)
		}
		if engine.WriteOnlyHash(key, desired, a.Fields()) == engine.WriteOnlyHash(key, rotated, a.Fields()) {
			t.Fatalf("rotation missed for %s", ref)
		}
		r[ref] = value
	}
}
