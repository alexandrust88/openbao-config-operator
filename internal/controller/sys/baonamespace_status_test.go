package sys

import (
	"errors"
	"reflect"
	"testing"

	"github.com/alexandrust88/openbao-config-operator/internal/engine"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestBaoNamespacePublicStatus(t *testing.T) {
	a := BaoNamespaceAdapter{}
	n := newNamespace(nil)
	observed := decodeRead(t, goldenNamespace)
	if err := a.WriteStatus(t.Context(), nil, n, observed); err != nil {
		t.Fatal(err)
	}
	if n.Status.NamespaceUUID != observed["uuid"] || n.Status.RemotePath != "openbao-config/child/" || n.Status.ID != "uwCelB" || n.Status.Locked == nil || *n.Status.Locked || n.Status.Tainted == nil || *n.Status.Tainted {
		t.Fatalf("incorrect namespace status: %+v", n.Status)
	}
	before := n.DeepCopy().Status
	if err := a.WriteStatus(t.Context(), nil, n, observed); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(before, n.Status) {
		t.Fatal("unchanged observation changes status")
	}
	if err := a.WriteStatus(t.Context(), nil, n, engine.Payload{}); err != nil {
		t.Fatal(err)
	}
	if n.Status.NamespaceUUID != "" || n.Status.RemotePath != "" || n.Status.Locked != nil || n.Status.Tainted != nil {
		t.Fatal("unsupported fields kept stale namespace observations")
	}
}

func TestBaoNamespaceTaintedStatusAndDisappearance(t *testing.T) {
	a := BaoNamespaceAdapter{}
	n := newNamespace(nil)
	observed := decodeRead(t, goldenNamespace)
	observed["tainted"] = true
	c := &recordingBao{reads: map[string]map[string]any{litSysNamespacesChild: observed}}
	if _, _, err := a.Observe(t.Context(), c, n); !errors.Is(err, engine.ErrInProgress) {
		t.Fatalf("wanted deletion in progress, got %v", err)
	}
	if n.Status.Tainted == nil || !*n.Status.Tainted || n.Status.NamespaceUUID == "" {
		t.Fatal("deletion in progress did not publish the observed namespace state")
	}
	if _, found, err := a.Observe(t.Context(), &recordingBao{}, n); err != nil || found {
		t.Fatalf("absent: found=%v err=%v", found, err)
	}
	if n.Status.ID != "" || n.Status.Tainted != nil || n.Status.NamespaceUUID != "" {
		t.Fatal("absent namespace kept stale observations")
	}
}

func TestBaoNamespaceInvalidPublicState(t *testing.T) {
	n := newNamespace(nil)
	n.Status.NamespaceUUID = "previous"
	if err := (BaoNamespaceAdapter{}).WriteStatus(t.Context(), nil, n, engine.Payload{"uuid": "replacement", "locked": "invalid"}); err == nil {
		t.Fatal("invalid lock state accepted")
	}
	if n.Status.NamespaceUUID != "previous" {
		t.Fatal("invalid response partially changed status")
	}
}

func TestBaoNamespaceParentFailurePreservesObservation(t *testing.T) {
	n := newNamespace(nil)
	n.Status.NamespaceUUID = "previous"
	missingParent := errors.Join(openbao.ErrNotFound, openbao.ErrNamespaceNotFound)
	_, found, err := (BaoNamespaceAdapter{}).Observe(t.Context(), &recordingBao{readErr: missingParent}, n)
	if found || !errors.Is(err, openbao.ErrNamespaceNotFound) || n.Status.NamespaceUUID != "previous" {
		t.Fatalf("missing parent treated as missing namespace: found=%v err=%v", found, err)
	}
}
