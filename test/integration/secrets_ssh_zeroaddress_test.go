//go:build integration

package integration

import (
	"context"
	"errors"
	"fmt"
	"path/filepath"
	"strings"
	"testing"
	"time"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/config"
	"sigs.k8s.io/controller-runtime/pkg/envtest"
	metricsserver "sigs.k8s.io/controller-runtime/pkg/metrics/server"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
	secretsv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/secrets/v1alpha1"
	"github.com/alexandrust88/openbao-config-operator/internal/controller/secrets"
	"github.com/alexandrust88/openbao-config-operator/internal/openbao"
)

func TestIntegrationSSHZeroAddress(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	e := sshZeroAddressSetup(ctx, t)
	mustWrite(ctx, t, e.bao, "sys/namespaces/ssh-child", nil)
	for _, ns := range []string{"", "ssh-child"} {
		name := ns
		if name == "" {
			name = "root"
		}
		t.Run(name, func(t *testing.T) { testSSHZeroAddress(ctx, t, e, ns) })
	}
}

func testSSHZeroAddress(ctx context.Context, t *testing.T, e env, ns string) {
	bao := e.bao.WithNamespace(ns)
	const mount = "ssh-override"
	const path = mount + "/config/zeroaddress"
	mustWrite(ctx, t, bao, "sys/mounts/"+mount, map[string]any{"type": "ssh"})
	mustWrite(ctx, t, bao, mount+"/roles/alice", map[string]any{"key_type": "otp", "default_user": "ubuntu", "cidr_list": "192.0.2.0/24", "exclude_cidr_list": "192.0.2.128/25"})
	for _, ip := range []string{"198.51.100.10", "192.0.2.200"} {
		sshOTPDenied(ctx, t, bao, mount, ip)
	}
	spec := secretsResourceSpec(commonv1alpha1.DeletionPolicyDelete)
	spec.Namespace = ns
	name := "ssh-zeroaddress-root"
	if ns != "" {
		name = "ssh-zeroaddress-child"
	}
	obj := &secretsv1alpha1.SSHZeroAddressConfig{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: namespace},
		Spec:       secretsv1alpha1.SSHZeroAddressConfigSpec{ResourceSpec: spec, MountPath: mount, AllowAnyAddress: true, Roles: []string{"alice", "bob"}},
	}
	mustCreate(ctx, t, e.k8s, obj)
	waitFor(t, "SSH override waits for roles", func() error {
		return expectSynced(ctx, e.k8s, obj, commonv1alpha1.ReasonReferenceNotReady, "does not exist")
	})
	mustWrite(ctx, t, bao, mount+"/roles/bob", map[string]any{"key_type": "otp", "default_user": "ubuntu", "cidr_list": "192.0.2.0/24", "exclude_cidr_list": "192.0.2.128/25"})
	waitFor(t, "SSH override ready", func() error { return expectReady(ctx, e.k8s, obj) })
	for _, ip := range []string{"198.51.100.10", "192.0.2.200"} {
		response, err := bao.Write(ctx, mount+"/creds/alice", map[string]any{"ip": ip, "username": "ubuntu"})
		if err != nil {
			t.Fatalf("OTP request rejected while override active: %v", err)
		}
		if key, ok := response["key"].(string); !ok || key == "" {
			t.Fatal("OTP response has no credential")
		}
	}
	mustWrite(ctx, t, bao, path, map[string]any{"roles": []string{"bob"}})
	waitFor(t, "SSH override drift repaired", func() error {
		observed, err := bao.Read(ctx, path)
		if err != nil {
			return err
		}
		if fmt.Sprint(observed["roles"]) != "[alice bob]" {
			return errors.New("override roles not restored")
		}
		return nil
	})
	if err := bao.Delete(ctx, mount+"/roles/alice"); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "deleted SSH role blocks override", func() error {
		return expectSynced(ctx, e.k8s, obj, commonv1alpha1.ReasonReferenceNotReady, "does not exist")
	})
	mustWrite(ctx, t, bao, mount+"/roles/alice", map[string]any{"key_type": "otp", "default_user": "ubuntu", "cidr_list": "192.0.2.0/24", "exclude_cidr_list": "192.0.2.128/25"})
	waitFor(t, "recreated role restores explicit desired override", func() error {
		observed, err := bao.Read(ctx, path)
		if err != nil {
			return err
		}
		if fmt.Sprint(observed["roles"]) != "[alice bob]" {
			return errors.New("override roles not restored")
		}
		return expectReady(ctx, e.k8s, obj)
	})
	mustWrite(ctx, t, bao, path, map[string]any{"roles": []string{"bob", "alice"}})
	secretsExpectNoWrites(t, "SSHZeroAddressConfig")
	if err := e.k8s.Delete(ctx, obj); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "SSH override deleted", func() error { return expectAbsent(ctx, bao, path) })
	waitFor(t, "SSH override resource gone", func() error { return expectGone(ctx, e.k8s, obj) })
	for _, ip := range []string{"198.51.100.10", "192.0.2.200"} {
		sshOTPDenied(ctx, t, bao, mount, ip)
	}

	obj.ResourceVersion = ""
	obj.UID = ""
	obj.Name += "-orphan"
	obj.Spec.DeletionPolicy = commonv1alpha1.DeletionPolicyOrphan
	obj.Status = secretsv1alpha1.SSHZeroAddressConfigStatus{}
	obj.Finalizers = nil
	obj.DeletionTimestamp = nil
	mustCreate(ctx, t, e.k8s, obj)
	waitFor(t, "orphan override ready", func() error { return expectReady(ctx, e.k8s, obj) })
	if err := e.k8s.Delete(ctx, obj); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "orphan resource gone", func() error { return expectGone(ctx, e.k8s, obj) })
	if _, err := bao.Read(ctx, path); err != nil {
		t.Fatalf("orphan override removed: %v", err)
	}
}

func sshOTPDenied(ctx context.Context, t *testing.T, bao openbao.Client, mount, ip string) {
	t.Helper()
	_, err := bao.Write(ctx, mount+"/creds/alice", map[string]any{"ip": ip, "username": "ubuntu"})
	var response *openbao.ResponseError
	if !errors.As(err, &response) || response.StatusCode != 400 || !strings.Contains(err.Error(), "IP does not belong to role") {
		t.Fatalf("expected CIDR rejection, got %v", err)
	}
}

func sshZeroAddressSetup(ctx context.Context, t *testing.T) env {
	t.Helper()
	root := repoRoot(t)
	baoBin, assets := secretsPrerequisites(t, root)
	bao, err := openbao.NewPool().Client(ctx, "ssh-zeroaddress", openbao.Config{
		Address: startBao(t, baoBin), Timeout: 10 * time.Second,
		Auth: openbao.TokenAuth{CredentialKey: "ssh-zeroaddress", Token: func(context.Context) (string, error) { return rootToken, nil }},
	})
	if err != nil {
		t.Fatal(err)
	}
	testEnv := &envtest.Environment{BinaryAssetsDirectory: assets, CRDInstallOptions: envtest.CRDInstallOptions{
		Paths: []string{filepath.Join(root, "config", "crd", "bases", "secrets.obco.dev_sshzeroaddressconfigs.yaml")}, ErrorIfPathMissing: true,
	}}
	cfg, err := testEnv.Start()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := testEnv.Stop(); err != nil {
			t.Logf("stop envtest: %v", err)
		}
	})
	scheme := runtime.NewScheme()
	for _, add := range []func(*runtime.Scheme) error{clientgoscheme.AddToScheme, secretsv1alpha1.AddToScheme} {
		if err := add(scheme); err != nil {
			t.Fatal(err)
		}
	}
	mgr, err := ctrl.NewManager(cfg, ctrl.Options{Scheme: scheme, Metrics: metricsserver.Options{BindAddress: "0"}, HealthProbeBindAddress: "0", Controller: config.Controller{SkipNameValidation: new(true)}})
	if err != nil {
		t.Fatal(err)
	}
	if err := secrets.SetupSSHZeroAddressConfig(mgr, staticConnections{client: bao}, itestEngineOptions()); err != nil {
		t.Fatal(err)
	}
	mgrCtx, stopMgr := context.WithCancel(ctx)
	done := make(chan error, 1)
	go func() { done <- mgr.Start(mgrCtx) }()
	t.Cleanup(func() {
		stopMgr()
		if err := <-done; err != nil {
			t.Logf("manager: %v", err)
		}
	})
	return env{k8s: mgr.GetClient(), bao: bao}
}
