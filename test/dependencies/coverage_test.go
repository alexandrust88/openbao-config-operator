package dependencies

import (
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"strings"
	"testing"

	"sigs.k8s.io/yaml"
)

func TestDependabotManifestCoverage(t *testing.T) {
	root := filepath.Join("..", "..")
	raw, err := os.ReadFile(filepath.Join(root, ".github", "dependabot.yml"))
	if err != nil {
		t.Fatal(err)
	}
	var config struct {
		Updates []struct {
			Ecosystem   string   `json:"package-ecosystem"`
			Directory   string   `json:"directory"`
			Directories []string `json:"directories"`
		} `json:"updates"`
	}
	if err := yaml.Unmarshal(raw, &config); err != nil {
		t.Fatal(err)
	}
	covered := map[string]bool{}
	for _, update := range config.Updates {
		dirs := update.Directories
		if update.Directory != "" {
			dirs = append(dirs, update.Directory)
		}
		for _, dir := range dirs {
			if !strings.HasPrefix(dir, "/") || strings.ContainsAny(dir, "*?[") {
				t.Fatalf("coverage check requires explicit repository directories, got %q", dir)
			}
			info, err := os.Stat(filepath.Join(root, strings.TrimPrefix(dir, "/")))
			if err != nil {
				t.Fatal(err)
			}
			if !info.IsDir() {
				t.Fatalf("Dependabot directory %q is not a directory", dir)
			}
			covered[update.Ecosystem+":"+path.Clean(dir)] = true
		}
	}
	cmd := exec.CommandContext(t.Context(), "git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
	cmd.Dir = root
	files, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	for file := range strings.SplitSeq(string(files), "\x00") {
		var ecosystem string
		dir := "/" + path.Dir(file)
		if dir == "/." {
			dir = "/"
		}
		switch base := path.Base(file); {
		case base == "go.mod":
			ecosystem = "gomod"
		case base == "package.json" || base == "package-lock.json":
			ecosystem = "npm"
		case strings.HasPrefix(base, "requirements") && strings.HasSuffix(base, ".txt"):
			ecosystem = "pip"
		case base == "action.yml" || base == "action.yaml":
			ecosystem = "github-actions"
		case strings.HasPrefix(file, ".github/workflows/") && (strings.HasSuffix(file, ".yml") || strings.HasSuffix(file, ".yaml")):
			ecosystem, dir = "github-actions", "/"
		default:
			continue
		}
		if !covered[ecosystem+":"+dir] {
			t.Errorf("%s has no Dependabot %s entry for %s", file, ecosystem, dir)
		}
	}
}
