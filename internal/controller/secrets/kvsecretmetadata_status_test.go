package secrets

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"k8s.io/apimachinery/pkg/api/equality"

	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestKVMetadataPublicStatus(t *testing.T) {
	a := KVSecretMetadataAdapter{}
	m := &secretsv1alpha1.KVSecretMetadata{}
	observed := engine.Payload{"current_version": json.Number("0"), "current_metadata_version": json.Number("1"), "created_time": "2026-11-28T12:25:21.938753Z", "custom_metadata": map[string]any{"private-note": "not-status"}}
	if err := a.WriteStatus(t.Context(), nil, m, observed); err != nil {
		t.Fatal(err)
	}
	if m.Status.DataVersion == nil || *m.Status.DataVersion != 0 || m.Status.MetadataVersion == nil || *m.Status.MetadataVersion != 1 || m.Status.RemoteCreatedTime == nil {
		t.Fatalf("missing public observations: %+v", m.Status)
	}
	encoded, err := json.Marshal(m.Status)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(encoded), "not-status") {
		t.Fatal("user metadata escaped into status")
	}
	var persisted secretsv1alpha1.KVSecretMetadataStatus
	if err := json.Unmarshal(encoded, &persisted); err != nil {
		t.Fatal(err)
	}
	m.Status = persisted
	if err := a.WriteStatus(t.Context(), nil, m, observed); err != nil {
		t.Fatal(err)
	}
	if !equality.Semantic.DeepEqual(persisted, m.Status) {
		t.Fatal("identical observation changes status after Kubernetes JSON roundtrip")
	}
	if err := a.WriteStatus(t.Context(), nil, m, engine.Payload{"current_version": nil}); err != nil {
		t.Fatal(err)
	}
	if m.Status.DataVersion != nil || m.Status.MetadataVersion != nil || m.Status.RemoteCreatedTime != nil {
		t.Fatal("missing fields retained stale observations")
	}
}

func TestKVMetadataMalformedStatus(t *testing.T) {
	for _, observed := range []engine.Payload{
		{"current_version": -1}, {"current_metadata_version": json.Number("1.5")}, {"current_version": "private-invalid"}, {"created_time": "private-invalid"}, {"created_time": true},
	} {
		m := &secretsv1alpha1.KVSecretMetadata{}
		m.Status.DataVersion = new(int64(4))
		err := (KVSecretMetadataAdapter{}).WriteStatus(t.Context(), nil, m, observed)
		if err == nil || strings.Contains(err.Error(), "private-invalid") {
			t.Fatalf("wanted redacted validation error, got %v", err)
		}
		if m.Status.DataVersion == nil || *m.Status.DataVersion != 4 {
			t.Fatal("invalid response partially replaced status")
		}
	}
}

func TestKVMetadataObserveAbsentAndDenied(t *testing.T) {
	a := KVSecretMetadataAdapter{}
	m := &secretsv1alpha1.KVSecretMetadata{}
	m.Status.DataVersion = new(int64(3))
	if _, found, err := a.Observe(context.Background(), &kvMetaBao{}, m); err != nil || found || m.Status.DataVersion != nil {
		t.Fatalf("absent metadata retained observation: found=%v err=%v", found, err)
	}
	m.Status.DataVersion = new(int64(3))
	denied := &openbao.ResponseError{StatusCode: 403}
	if _, found, err := a.Observe(context.Background(), &kvMetaBao{metaErr: denied}, m); !errors.Is(err, denied) || found || m.Status.DataVersion == nil {
		t.Fatalf("read failure changed last observation: found=%v err=%v", found, err)
	}
}

func TestKVMetadataNamespaceFailurePreservesObservation(t *testing.T) {
	m := &secretsv1alpha1.KVSecretMetadata{}
	m.Status.DataVersion = new(int64(3))
	missingNamespace := errors.Join(openbao.ErrNotFound, openbao.ErrNamespaceNotFound)
	_, found, err := (KVSecretMetadataAdapter{}).Observe(t.Context(), &kvMetaBao{metaErr: missingNamespace}, m)
	if found || !errors.Is(err, openbao.ErrNamespaceNotFound) || m.Status.DataVersion == nil || *m.Status.DataVersion != 3 {
		t.Fatalf("missing namespace treated as missing metadata: found=%v err=%v", found, err)
	}
}

func TestKVNamespaceFailureStopsWrites(t *testing.T) {
	bao := &kvMetaBao{metaErr: errors.Join(openbao.ErrNotFound, openbao.ErrNamespaceNotFound)}
	_, err := (KVSecretMetadataAdapter{}).Write(t.Context(), bao, &secretsv1alpha1.KVSecretMetadata{}, engine.Payload{}, false)
	if !errors.Is(err, openbao.ErrNamespaceNotFound) || bao.wrote != nil {
		t.Fatalf("metadata write after namespace loss: wrote=%t err=%v", bao.wrote != nil, err)
	}
	if _, _, err := kvMetadataCAS(t.Context(), bao, "kv", nil); !errors.Is(err, openbao.ErrNamespaceNotFound) {
		t.Errorf("mount config ignored namespace loss: %v", err)
	}
	if _, _, found, err := readKV(t.Context(), bao, "kv", "app", 2); found || !errors.Is(err, openbao.ErrNamespaceNotFound) {
		t.Errorf("data read returned found=%v err=%v", found, err)
	}
}
