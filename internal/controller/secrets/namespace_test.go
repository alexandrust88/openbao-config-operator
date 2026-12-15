package secrets

import (
	"errors"
	"testing"

	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestNamespaceLossDoesNotTriggerCreation(t *testing.T) {
	checkMissingNamespace(t, SSHCAAdapter{}, &secretsv1alpha1.SSHCA{})
	checkMissingNamespace(t, TransitKeyAdapter{}, &secretsv1alpha1.TransitKey{})
	checkMissingNamespace(t, TOTPKeyAdapter{}, &secretsv1alpha1.TOTPKey{})
	checkMissingNamespace(t, PKIKeyAdapter{}, &secretsv1alpha1.PKIKey{})
	checkMissingNamespace(t, PKIIssuerAdapter{}, &secretsv1alpha1.PKIIssuer{})
	checkMissingNamespace(t, DatabaseConnectionAdapter{}, &secretsv1alpha1.DatabaseConnection{})
	checkMissingNamespace(t, NomadSecretsConfigAdapter{}, &secretsv1alpha1.NomadSecretsConfig{})
}

func checkMissingNamespace[T engine.Object](t *testing.T, adapter engine.Observer[T], obj T) {
	t.Helper()
	bao := &cloudFakeClient{readErr: errors.Join(openbao.ErrNotFound, openbao.ErrNamespaceNotFound)}
	_, found, err := adapter.Observe(t.Context(), bao, obj)
	if found || !errors.Is(err, openbao.ErrNamespaceNotFound) {
		t.Errorf("%T reported found=%t, err=%v for a missing namespace", adapter, found, err)
	}
}
