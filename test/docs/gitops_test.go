//go:build docs

package docs

import "testing"

// Validate the checked-in public GitOps configuration against the installed CRD schema.
func gitopsFixtures(t *testing.T) []source {
	t.Helper()
	sources := fileSources(t, root, "gitops/config", "kustomization.yaml")
	if len(sources) == 0 {
		t.Fatal("public GitOps configuration must not be empty")
	}
	for _, scenario := range []string{"approle", "cert-auth", "credentials", "mfa", "radius-mounts", "radius", "provider"} {
		sources = append(sources, fileSources(t, root, "gitops/scenarios/"+scenario, "kustomization.yaml")...)
	}
	return sources
}
