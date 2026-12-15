//go:build integration

package integration

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	sysv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/sys/v1alpha1"
)

type collectorRecord struct {
	Type    string `json:"type"`
	Request struct {
		ID   string `json:"id"`
		Path string `json:"path"`
	} `json:"request"`
}

type auditCollector struct {
	mu      sync.Mutex
	records []collectorRecord
}

func (c *auditCollector) add(record collectorRecord) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.records = append(c.records, record)
}

func (c *auditCollector) delivered(path string) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	requests := map[string]bool{}
	for _, record := range c.records {
		if record.Request.Path == path && record.Type == "request" && record.Request.ID != "" {
			requests[record.Request.ID] = true
		}
	}
	for _, record := range c.records {
		if record.Request.Path == path && record.Type == "response" && requests[record.Request.ID] {
			return nil
		}
	}
	return fmt.Errorf("no correlated audit request and response for %s", path)
}

func (c *auditCollector) absent(path string) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	for _, record := range c.records {
		if record.Request.Path == path {
			return fmt.Errorf("deleted audit device still delivered %s", path)
		}
	}
	return nil
}

func TestIntegrationAuditCollectors(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	e := audSetup(ctx, t)
	mustWrite(ctx, t, e.configured, "sys/namespaces/audit-collector-child", nil)
	for _, typ := range []sysv1alpha1.AuditType{"http", "socket"} {
		t.Run(string(typ), func(t *testing.T) {
			collector := &auditCollector{}
			options := map[string]sysv1alpha1.AuditOptionValue{"format": "json"}
			if typ == "http" {
				receiver := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					var record collectorRecord
					if r.Method != http.MethodPost || json.NewDecoder(r.Body).Decode(&record) != nil {
						w.WriteHeader(http.StatusBadRequest)
						return
					}
					collector.add(record)
					w.WriteHeader(http.StatusOK)
				}))
				t.Cleanup(receiver.Close)
				options["uri"] = sysv1alpha1.AuditOptionValue(receiver.URL)
			} else {
				options["address"] = sysv1alpha1.AuditOptionValue(auditTCPCollector(t, collector))
				options["socket_type"] = "tcp"
			}
			name := "collector-" + string(typ)
			audit := &sysv1alpha1.Audit{
				ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: namespace, Annotations: map[string]string{commonv1alpha1.AnnotationAllowDestructiveDelete: "true"}},
				Spec:       sysv1alpha1.AuditSpec{ResourceSpec: audSpec(audConfigured, commonv1alpha1.DeletionPolicyDelete), Type: typ, Options: options},
			}
			mustCreate(ctx, t, e.k8s, audit)
			waitFor(t, "collector audit ready", func() error { return expectReady(ctx, e.k8s, audit) })
			exercise := func(phase string, wantDelivery bool) {
				t.Helper()
				for _, ns := range []string{"", "audit-collector-child"} {
					scope := "root"
					if ns != "" {
						scope = "child"
					}
					path := "sys/policies/acl/" + name + "-" + scope + "-" + phase
					mustWrite(ctx, t, e.configured.WithNamespace(ns), path, map[string]any{"policy": `path "collector/*" { capabilities = ["read"] }`})
					if wantDelivery {
						waitFor(t, "collector receives "+scope+" "+phase, func() error { return collector.delivered(path) })
					} else {
						stayFor(t, "deleted collector remains silent", 2*driftInterval, func() error { return collector.absent(path) })
					}
				}
			}
			exercise("created", true)

			changed := audit.DeepCopy()
			changed.Spec.Description = "unsupported replacement"
			if err := e.k8s.Update(ctx, changed); !apierrors.IsInvalid(err) {
				t.Fatalf("audit device update: got %v, want immutable-field rejection", err)
			}
			exercise("rejected-update", true)

			audDisable(ctx, t, e.configured, name)
			waitFor(t, "removed collector restored", func() error {
				return audExpectDevice(ctx, e.configured, name+"/", map[string]any{"type": string(typ)})
			})
			exercise("restored", true)

			if err := e.k8s.Delete(ctx, audit); err != nil {
				t.Fatal(err)
			}
			waitFor(t, "collector CR gone", func() error { return expectGone(ctx, e.k8s, audit) })
			if err := audExpectNoDevice(ctx, e.configured, name+"/"); err != nil {
				t.Fatal(err)
			}
			exercise("deleted", false)
		})
	}
}

func auditTCPCollector(t *testing.T, collector *auditCollector) string {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	var connections []net.Conn
	var readers sync.WaitGroup
	accepted := make(chan struct{})
	go func() {
		defer close(accepted)
		for {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			connections = append(connections, conn)
			readers.Go(func() {
				defer func() { _ = conn.Close() }()
				decoder := json.NewDecoder(conn)
				for {
					var record collectorRecord
					if err := decoder.Decode(&record); err != nil {
						return
					}
					collector.add(record)
				}
			})
		}
	}()
	t.Cleanup(func() {
		_ = listener.Close()
		<-accepted
		for _, conn := range connections {
			_ = conn.Close()
		}
		readers.Wait()
	})
	return listener.Addr().String()
}
