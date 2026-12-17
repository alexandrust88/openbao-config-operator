package testenv

import (
	"debug/buildinfo"
	"os"
	"path/filepath"
	"testing"
)

func TestManagerBinary(t *testing.T) {
	root := t.TempDir()
	t.Setenv("GOPROXY", "off")
	t.Setenv("GOWORK", "off")
	t.Setenv("CGO_ENABLED", "1")
	if got := ManagerBinary(t, root, "prebuilt"); got != "prebuilt" {
		t.Fatalf("unexpected override %q", got)
	}
	if err := os.Mkdir(filepath.Join(root, "cmd"), 0o755); err != nil {
		t.Fatal(err)
	}
	for path, content := range map[string]string{
		"go.mod":      "module example.com/fixture\n\ngo 1.26\n",
		"cmd/main.go": "package main\nfunc main() {}\n",
	} {
		if err := os.WriteFile(filepath.Join(root, path), []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	info, err := buildinfo.ReadFile(ManagerBinary(t, root, ""))
	if err != nil {
		t.Fatal(err)
	}
	settings := make(map[string]string)
	for _, s := range info.Settings {
		settings[s.Key] = s.Value
	}
	if settings["CGO_ENABLED"] != "0" || settings["-trimpath"] != "true" {
		t.Fatalf("unexpected CGO_ENABLED=%q -trimpath=%q", settings["CGO_ENABLED"], settings["-trimpath"])
	}
}
