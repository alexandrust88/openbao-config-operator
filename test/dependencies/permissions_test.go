package dependencies

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"sigs.k8s.io/yaml"
)

func TestWorkflowTokenBoundaries(t *testing.T) {
	files, err := filepath.Glob("../../.github/workflows/*.y*ml")
	if err != nil || len(files) == 0 {
		t.Fatalf("workflow discovery: %v", err)
	}
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var workflow struct {
			Permissions map[string]string `json:"permissions"`
			Jobs        map[string]struct {
				Permissions map[string]string `json:"permissions"`
				Steps       []struct {
					Uses string         `json:"uses"`
					With map[string]any `json:"with"`
				} `json:"steps"`
			} `json:"jobs"`
		}
		if err := yaml.Unmarshal(raw, &workflow); err != nil {
			t.Fatalf("%s: %v", file, err)
		}
		if workflow.Permissions == nil || len(workflow.Permissions) > 0 {
			t.Errorf("%s must deny permissions by default", file)
		}
		for name, job := range workflow.Jobs {
			id := filepath.Base(file) + "/" + name
			switch id {
			case "release.yml/build-image", "release-please.yml/release-pr", "labels.yml/preview":
				for scope, access := range job.Permissions {
					if access == "write" {
						t.Errorf("%s must not grant %s: write", id, scope)
					}
				}
			}
			for _, step := range job.Steps {
				if !strings.HasPrefix(step.Uses, "actions/checkout@") {
					continue
				}
				if step.With["persist-credentials"] != false {
					t.Errorf("%s must disable checkout credentials", id)
				}
				if strings.HasPrefix(id, "platform-provenance.yml/") || strings.HasPrefix(id, "slsa-provenance.yml/") {
					t.Errorf("%s must not check out build sources", id)
				}
			}
		}
	}
}
