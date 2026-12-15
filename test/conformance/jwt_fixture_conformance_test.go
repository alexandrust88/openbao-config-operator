//go:build conformance

package conformance

import "testing"

func confJWTKeyFixture(t *testing.T, k *confKind) {
	t.Helper()
	k.Docs, k.GenDocs = jwtKeyFixture(t, k.Kind, k.Docs, k.GenDocs)
}
