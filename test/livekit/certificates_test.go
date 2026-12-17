//go:build integration

package livekit

import (
	"crypto/x509"
	"encoding/base32"
	"encoding/pem"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"github.com/alexandrust88/openbao-config-operator/test/testenv"
)

func generateInputFixtures(t *testing.T, inputs string) string {
	t.Helper()
	if _, err := exec.LookPath("openssl"); err != nil {
		testenv.SkipOrFail(t, "openssl is required to generate live kit fixtures")
	}
	dir := t.TempDir()
	// Capture the generated Secret files without needing a Kubernetes API server.
	kubectl := `#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  get) exit 1 ;;
  create)
    for arg in "$@"; do
      case "$arg" in
        --from-file=*) value=${arg#--from-file=}; cp "${value#*=}" "$FIXTURE_OUT/${value%%=*}" ;;
      esac
    done ;;
  label) ;;
  *) exit 1 ;;
esac
`
	if err := os.WriteFile(filepath.Join(dir, "kubectl"), []byte(kubectl), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "input-secrets.txt"), []byte(inputs), 0o600); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(filepath.Join(kitDir(repoRoot(t)), "create-secrets.sh"), "--namespace", "fixture", dir)
	cmd.Env = append(os.Environ(), "PATH="+dir+string(os.PathListSeparator)+os.Getenv("PATH"), "FIXTURE_OUT="+dir)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("generate input fixtures: %v\n%s", err, out)
	}
	return dir
}

func TestKubernetesCAFixture(t *testing.T) {
	dir := generateInputFixtures(t, "live-k8s-ca ca.crt ca-cert\n")
	raw, err := os.ReadFile(filepath.Join(dir, "ca.crt"))
	if err != nil {
		t.Fatal(err)
	}
	block, rest := pem.Decode(raw)
	if block == nil || block.Type != "CERTIFICATE" || len(rest) != 0 {
		t.Fatal("expected a single PEM certificate")
	}
	cert, err := x509.ParseCertificate(block.Bytes)
	if err != nil || !cert.IsCA || cert.CheckSignatureFrom(cert) != nil {
		t.Fatal("expected a self-signed CA")
	}
}

func TestTOTPURLFixture(t *testing.T) {
	var previous string
	for range 2 {
		dir := generateInputFixtures(t, "live-totp-carol url totp-url\n")
		raw, err := os.ReadFile(filepath.Join(dir, "url"))
		if err != nil {
			t.Fatal(err)
		}
		u, err := url.Parse(string(raw))
		if err != nil || u.Scheme != "otpauth" || u.Host != "totp" || u.Query().Get("algorithm") != "SHA512" {
			t.Fatal("invalid TOTP URL")
		}
		seed := u.Query().Get("secret")
		key, err := base32.StdEncoding.WithPadding(base32.NoPadding).DecodeString(seed)
		if err != nil || len(key) != 64 || seed == previous {
			t.Fatal("TOTP fixture must generate a fresh 512-bit seed")
		}
		previous = seed
	}
}

func TestDatabaseTLSFixtures(t *testing.T) {
	baoBin := testenv.RequireBao(t)
	dir := generateInputFixtures(t, "live-db-tls client.pem pem-bundle\nlive-db-tls client.json pem-json\n")
	b := startBao(t, baoBin, t.TempDir(), "database-tls")
	if _, _, err := b.do("", http.MethodPost, "sys/mounts/database", map[string]any{"type": "database"}); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct{ file, field string }{{"client.pem", "pem_bundle"}, {"client.json", "pem_json"}} {
		t.Run(tc.field, func(t *testing.T) {
			raw, err := os.ReadFile(filepath.Join(dir, tc.file))
			if err != nil {
				t.Fatal(err)
			}
			body := map[string]any{
				"plugin_name": "influxdb-database-plugin", "verify_connection": false,
				"host": "influxdb.example.invalid", "username": "fixture", "password": "fixture-only",
				"tls": true, tc.field: string(raw),
			}
			if _, _, err := b.do("", http.MethodPost, "database/config/"+tc.field, body); err != nil {
				t.Fatal(err)
			}
		})
	}
}
