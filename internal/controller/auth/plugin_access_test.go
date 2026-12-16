package auth

import (
	"encoding/base64"
	"errors"
	"maps"
	"reflect"
	"slices"
	"testing"
	"time"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	authv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/auth/v1alpha1"
	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
)

func TestRADIUSFallbackRevocation(t *testing.T) {
	a := RADIUSAuthConfigAdapter{}
	obj := &authv1alpha1.RADIUSAuthConfig{Spec: authv1alpha1.RADIUSAuthConfigSpec{
		MountPath: "falcon-alpha", Host: "radius.example.test", Port: new(int32(2812)), NASPort: new(int32(0)), NASIdentifier: "falcon",
		DialTimeout: &metav1.Duration{Duration: 3 * time.Second}, ReadTimeout: &metav1.Duration{Duration: 9 * time.Second},
		SecretSecretRef: commonv1alpha1.SecretKeySelector{Name: "falcon", Key: "shared"},
		TokenFields:     authv1alpha1.TokenFields{TokenBaseFields: authv1alpha1.TokenBaseFields{TokenNoDefaultPolicy: new(true)}, TokenPolicies: []string{"pilot"}},
	}}
	ref := obj.Spec.SecretSecretRef
	resolver := credResolver{secrets: map[string]map[string][]byte{ref.Name: {ref.Key: []byte("fixture")}}}
	want := engine.Payload{"host": "radius.example.test", "port": int32(2812), "nas_port": int32(0), "nas_identifier": "falcon",
		"secret": "fixture", "dial_timeout": int64(3), "read_timeout": int64(9), "token_no_default_policy": true, "token_policies": []string{"pilot"}}
	desired, err := a.Desired(t.Context(), resolver, obj)
	if err != nil || !reflect.DeepEqual(desired, want) {
		t.Fatalf("incorrect defaults or omitted fallback policy: %v", err)
	}
	obj.Spec.UnregisteredUserPolicies = []string{}
	desired, err = a.Desired(t.Context(), resolver, obj)
	if err != nil {
		t.Fatal(err)
	}
	observed := maps.Clone(want)
	delete(observed, "secret")
	observed[radiusUnregisteredPolicies] = []any{"former-access"}
	if diff := engine.Diff(desired, observed, a.Fields()); !slices.Equal(diff, []string{radiusUnregisteredPolicies}) {
		t.Fatalf("fallback revocation diff %v", diff)
	}
	b := &pluginWriteBao{}
	if _, err = a.Write(t.Context(), b, obj, desired, false); err != nil {
		t.Fatal(err)
	}
	want[radiusUnregisteredPolicies] = ""
	if b.path != "auth/falcon-alpha/config" || !reflect.DeepEqual(b.data, want) {
		t.Fatal("clearing fallback access must preserve token policies and send an empty string")
	}
	resolver.secrets[ref.Name][ref.Key] = []byte("replacement")
	rotated, err := a.Desired(t.Context(), resolver, obj)
	if err != nil {
		t.Fatal(err)
	}
	key := make([]byte, 32)
	if engine.WriteOnlyHash(key, desired, a.Fields()) == engine.WriteOnlyHash(key, rotated, a.Fields()) {
		t.Fatal("shared secret rotation was not detected")
	}
}

func TestPluginPolicyRemoval(t *testing.T) {
	for _, policies := range [][]string{nil, {}, {"pilot"}} {
		user := &authv1alpha1.RADIUSAuthUser{Spec: authv1alpha1.RADIUSAuthUserSpec{MountPath: "comet", Name: "alpha", Policies: policies}}
		group := &authv1alpha1.KerberosAuthGroup{Spec: authv1alpha1.KerberosAuthGroupSpec{MountPath: "jet", Name: "theta", Policies: policies}}
		radius, kerberos := RADIUSAuthUserAdapter{}, KerberosAuthGroupAdapter{}
		if radius.Path(user) != "auth/comet/users/alpha" || kerberos.Path(group) != "auth/jet/groups/theta" {
			t.Fatal("mapping resolved to the wrong mount or principal")
		}
		check := func(want engine.Payload, err error) {
			t.Helper()
			if err != nil {
				t.Fatal(err)
			}
			if policies == nil {
				if _, set := want["policies"]; set {
					t.Fatal("omitted policies must remain unmanaged")
				}
			} else if !reflect.DeepEqual(want["policies"], policies) {
				t.Fatal("explicit policies missing from payload")
			}
		}
		check(radius.Desired(t.Context(), nil, user))
		check(kerberos.Desired(t.Context(), nil, group))
	}
}

func TestKerberosKeytabRotation(t *testing.T) {
	a := KerberosAuthConfigAdapter{}
	obj := &authv1alpha1.KerberosAuthConfig{Spec: authv1alpha1.KerberosAuthConfigSpec{
		MountPath: "jet", ServiceAccount: "HTTP/jet.example.test", KeytabSecretRef: commonv1alpha1.SecretKeySelector{Name: "jet", Key: "keytab"},
		RemoveInstanceName: new(false), AddGroupAliases: new(true)}}
	r := credResolver{secrets: map[string]map[string][]byte{"jet": {"keytab": {0, 255, 1, 10}}}}
	desired, err := a.Desired(t.Context(), r, obj)
	if err != nil {
		t.Fatal(err)
	}
	if a.Path(obj) != "auth/jet/config" || desired["keytab"] != base64.StdEncoding.EncodeToString([]byte{0, 255, 1, 10}) {
		t.Fatal("binary keytab must be encoded exactly once on the selected mount")
	}
	observed := engine.Payload{"service_account": "HTTP/jet.example.test", "remove_instance_name": false, "add_group_aliases": true}
	if diff := engine.Diff(desired, observed, a.Fields()); len(diff) != 0 || len(desired) != 4 {
		t.Fatalf("keytab-free readback diff %v", diff)
	}
	r.secrets["jet"]["keytab"][2]++
	rotated, err := a.Desired(t.Context(), r, obj)
	if err != nil {
		t.Fatal(err)
	}
	key := make([]byte, 32)
	if engine.WriteOnlyHash(key, desired, a.Fields()) == engine.WriteOnlyHash(key, rotated, a.Fields()) {
		t.Fatal("keytab rotation was not detected")
	}
}

func TestKerberosLDAPTransport(t *testing.T) {
	a := KerberosAuthLDAPConfigAdapter{}
	obj := &authv1alpha1.KerberosAuthLDAPConfig{Spec: authv1alpha1.KerberosAuthLDAPConfigSpec{
		MountPath: "jet", LDAPConnectionFields: authv1alpha1.LDAPConnectionFields{
			URL: "LDAPS://IPA.EXAMPLE.TEST", UserAttr: "UID", DenyNullBind: new(true), InsecureTLS: new(false), StartTLS: new(false),
			BindDN: "uid=search,dc=example", BindPassSecretRef: &commonv1alpha1.SecretKeySelector{Name: "jet-reader", Key: "bind"},
			ClientTLSCert: "fixture-cert", ClientTLSKeySecretRef: &commonv1alpha1.SecretKeySelector{Name: "jet-client", Key: "tls.key"},
			TLSMinVersion: "tls12", TLSMaxVersion: "tls13", MaxPageSize: new(int32(300)),
			RequestTimeout: &metav1.Duration{Duration: 7 * time.Second}, ConnectionTimeout: &metav1.Duration{Duration: 2 * time.Second}},
		TokenFields: authv1alpha1.TokenFields{TokenTTL: &metav1.Duration{Duration: 5 * time.Minute}, TokenPolicies: []string{"pilot"}},
	}}
	r := credResolver{secrets: map[string]map[string][]byte{"jet-reader": {"bind": []byte("fixture-bind")}}}
	if p, err := a.Desired(t.Context(), r, obj); !errors.Is(err, engine.ErrReferenceNotReady) || p != nil {
		t.Fatal("missing TLS key must not yield a partial configuration")
	}
	r.secrets["jet-client"] = map[string][]byte{"tls.key": []byte("fixture-key")}
	desired, err := a.Desired(t.Context(), r, obj)
	if err != nil {
		t.Fatal(err)
	}
	want := engine.Payload{"url": "ldaps://ipa.example.test", "userattr": "uid", "deny_null_bind": true, "insecure_tls": false, "starttls": false,
		"binddn": "uid=search,dc=example", "bindpass": "fixture-bind", "client_tls_cert": "fixture-cert", "client_tls_key": "fixture-key",
		"tls_min_version": "tls12", "tls_max_version": "tls13", "max_page_size": int32(300), "request_timeout": int64(7), "connection_timeout": int64(2),
		"token_ttl": int64(300), "token_policies": []string{"pilot"}}
	if a.Path(obj) != "auth/jet/config/ldap" || !reflect.DeepEqual(desired, want) {
		t.Fatal("incorrect Kerberos LDAP configuration")
	}
	for _, key := range []string{"client_tls_key", "client_tls_cert", "bindpass"} {
		delete(want, key)
	}
	if diff := engine.Diff(desired, want, a.Fields()); len(diff) != 0 {
		t.Fatalf("redacted readback diff %v", diff)
	}
	want["insecure_tls"] = true
	if diff := engine.Diff(desired, want, a.Fields()); !slices.Equal(diff, []string{"insecure_tls"}) {
		t.Fatalf("TLS downgrade diff %v", diff)
	}
}
