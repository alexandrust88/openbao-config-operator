# Image URL to use all building/pushing image targets
IMG ?= controller:latest

VERSION ?= $(shell git describe --tags --always --dirty 2>/dev/null || echo dev)
COMMIT ?= $(shell git rev-parse --verify -q HEAD 2>/dev/null || echo unknown)
LDFLAGS ?= -s -w -buildid= -X main.version=$(VERSION) -X main.commit=$(COMMIT)
MANAGER_BUILD = CGO_ENABLED=0 go build -mod=readonly -trimpath -buildvcs=false -ldflags "$(LDFLAGS)"

CHART_DIR ?= charts/openbao-config-operator

# Get the currently used golang install path (in GOPATH/bin, unless GOBIN is set)
ifeq (,$(shell go env GOBIN))
GOBIN=$(shell go env GOPATH)/bin
else
GOBIN=$(shell go env GOBIN)
endif

# CONTAINER_TOOL defines the container tool to be used for building images.
# Be aware that the target commands are only tested with Docker which is
# scaffolded by default. However, you might want to replace it to use other
# tools. (i.e. podman)
CONTAINER_TOOL ?= docker

# Setting SHELL to bash allows bash commands to be executed by recipes.
# Options are set to exit when a recipe line exits non-zero or a piped command fails.
SHELL = /usr/bin/env bash -o pipefail
.SHELLFLAGS = -ec

.PHONY: all
all: build

##@ General

# The help target prints out all targets with their descriptions organized
# beneath their categories. The categories are represented by '##@' and the
# target descriptions by '##'. The awk command is responsible for reading the
# entire set of makefiles included in this invocation, looking for lines of the
# file as xyz: ## something, and then pretty-format the target and help. Then,
# if there's a line with ##@ something, that gets pretty-printed as a category.
# More info on the usage of ANSI control characters for terminal formatting:
# https://en.wikipedia.org/wiki/ANSI_escape_code#SGR_parameters
# More info on the awk command:
# http://linuxcommand.org/lc3_adv_awk.php

.PHONY: help
help: ## Display this help.
	@awk 'BEGIN {FS = ":.*##"; printf "\nUsage:\n  make \033[36m<target>\033[0m\n"} /^[a-zA-Z_0-9-]+:.*?##/ { printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2 } /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) } ' $(MAKEFILE_LIST)

##@ Development

.PHONY: manifests
manifests: controller-gen ## Generate WebhookConfiguration, ClusterRole and CustomResourceDefinition objects.
	"$(CONTROLLER_GEN)" rbac:roleName=manager-role crd webhook paths="./api/...;./internal/...;./cmd/..." output:crd:artifacts:config=config/crd/bases

.PHONY: generate
generate: controller-gen ## Generate code containing DeepCopy, DeepCopyInto, and DeepCopyObject method implementations.
	"$(CONTROLLER_GEN)" object:headerFile="hack/boilerplate.go.txt" paths="./api/..."

.PHONY: chart-sync
chart-sync: manifests yq ## Copy the generated CRDs and manager RBAC rules into the Helm chart and the CRD kustomizations.
	YQ="$(YQ)" hack/chart/sync-crds.sh
	YQ="$(YQ)" hack/chart/sync-rbac.sh
	hack/chart/sync-crd-kustomization.sh

.PHONY: samples
samples: ## Regenerate examples-generated/ from the CRDs in config/crd/bases.
	go run ./hack/samplegen -crds config/crd/bases -out examples-generated

.PHONY: test-samples
test-samples: setup-envtest ## Dry-run every generated sample against envtest with the CRDs installed.
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" go test ./test/samplegen/... -count=1 -v

TEST_DOCS_FLAGS ?= -v

.PHONY: test-docs
test-docs: setup-envtest ## Dry-run every manifest in examples/, examples-generated/ and the docs pages against envtest; check snippet includes.
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" go test -tags docs ./test/docs/... -count=1 $(TEST_DOCS_FLAGS)

.PHONY: docs-lint
docs-lint: ## Shellcheck the quickstart, tutorial and uninstall scripts that the docs include (shellcheck from PATH or SHELLCHECK).
	"$${SHELLCHECK:-shellcheck}" hack/docs/quickstart.sh hack/docs/tutorials.sh hack/docs/tutorial-*.sh hack/docs/uninstall.sh

DOCS_PYTHON ?= python3

.PHONY: helm-values-docs
helm-values-docs: ## Regenerate docs/reference/helm-values.md from chart values.yaml and values.schema.json (needs pyyaml from hack/docs/requirements.txt).
	mkdir -p .tmp
	"$(DOCS_PYTHON)" hack/docs/helmvalues.py > .tmp/helm-values.md
	mv .tmp/helm-values.md docs/reference/helm-values.md


.PHONY: api-coverage
api-coverage: ## Check api-coverage/classification.yaml against the OpenAPI snapshots and regenerate docs/api-coverage.md.
	go run ./hack/apicoverage

.PHONY: verify-generated
verify-generated: generate manifests chart-sync samples ## Fail when regenerating code, manifests, samples or the chart changes the tree.
	git diff --exit-code -- api config charts examples-generated
	@untracked="$$(git ls-files --others --exclude-standard -- api config charts examples-generated)"; \
	if [ -n "$$untracked" ]; then echo "untracked generated files:"; echo "$$untracked"; exit 1; fi

.PHONY: fmt
fmt: ## Run go fmt against code.
	go fmt ./...

.PHONY: fmt-check
fmt-check: ## Fail when any Go file is not gofmt-formatted.
	@unformatted="$$(gofmt -l $$(find . -name '*.go' -not -path './.tmp/*' -not -path './bin/*'))"; \
	if [ -n "$$unformatted" ]; then echo "gofmt needed:"; echo "$$unformatted"; exit 1; fi

.PHONY: vet
vet: ## Run go vet against code.
	go vet ./...

.PHONY: mod-check
mod-check: ## Fail when go.mod or go.sum is not tidy, or a downloaded module does not match go.sum.
	go mod tidy -diff
	go mod verify

.PHONY: check
check: fmt-check vet mod-check lint test test-docs verify-generated api-coverage helm-lint validate-manifests ## Run the fast subset of the PR gate (no integration, namespaces or e2e).

.PHONY: test-unit
test-unit: ## Run unit tests that need no envtest control plane.
	go test $$(go list -f '{{.ImportPath}} {{join .TestImports " "}} {{join .XTestImports " "}}' ./... | \
		awk '!/controller-runtime\/pkg\/envtest/ {print $$1}') -coverprofile cover-unit.out

.PHONY: test
test: setup-envtest ## Run unit and envtest tests; bao-backed ones use bao on PATH, BAO_BIN, or make bao.
	BAO_BIN="$${BAO_BIN:-$$(command -v bao || echo "$(BAO)")}" \
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" go test $$(go list ./... | grep -v -e /test/e2e -e /test/integration) -race -coverprofile cover.out

# CI shards the suite with INTEGRATION_RUN / INTEGRATION_SKIP (go test -run / -skip regexes).
INTEGRATION_RUN ?= .
INTEGRATION_SKIP ?=
INTEGRATION_FLAGS ?= -timeout 25m

.PHONY: test-integration
test-integration: setup-envtest ## Run integration tests against bao server -dev (bao on PATH, BAO_BIN, or make bao) and envtest.
	BAO_BIN="$${BAO_BIN:-$$(command -v bao || echo "$(BAO)")}" \
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" \
	go test -tags integration ./test/integration/... ./internal/importer/... -count=1 $(INTEGRATION_FLAGS) \
		-run '$(INTEGRATION_RUN)' -skip '$(INTEGRATION_SKIP)'

.PHONY: test-conformance
test-conformance: setup-envtest ## Run the conformance matrix (no-write and default tests per kind) against bao server -dev and envtest.
	BAO_BIN="$${BAO_BIN:-$$(command -v bao || echo "$(BAO)")}" \
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" \
	go test -tags conformance ./test/conformance/... -count=1 -timeout 100m -v

.PHONY: test-namespaces
test-namespaces: setup-envtest ## Run the namespace matrix (every built-in kind per connection mode) against bao server -dev and envtest.
	BAO_BIN="$${BAO_BIN:-$$(command -v bao || echo "$(BAO)")}" \
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" \
	go test -tags integration ./test/nsmatrix/... -count=1 -race -timeout 40m -v

.PHONY: live-render
live-render: kustomize ## Render every live kit overlay (examples/live/overlays/<mode>/<variant>) to .tmp/live-render.
	@mkdir -p .tmp/live-render
	@for overlay in examples/live/overlays/*/*; do \
		out=".tmp/live-render/$$(echo "$${overlay#examples/live/overlays/}" | tr / -).yaml"; \
		"$(KUSTOMIZE)" build "$$overlay" > "$$out" || exit 1; \
		echo "$$out"; \
	done

.PHONY: test-livekit
test-livekit: setup-envtest kustomize ## Check the live kit: render, coverage, full fields, enum values, one-of branches, CRD validation, and root and child overlays against bao server -dev.
	BAO_BIN="$${BAO_BIN:-$$(command -v bao || echo "$(BAO)")}" \
	KUSTOMIZE="$(KUSTOMIZE)" \
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" \
	go test -tags integration ./test/livekit/... -count=1 -timeout 45m -v

# TODO(user): To use a different vendor for e2e tests, modify the setup under 'tests/e2e'.
# The default setup assumes Kind is pre-installed and builds/loads the Manager Docker image locally.
KIND_CLUSTER ?= openbao-config-operator-test-e2e

.PHONY: setup-test-e2e
setup-test-e2e: kind ## Set up a Kind cluster for e2e tests if it does not exist
	@case "$$("$(KIND)" get clusters)" in \
		*"$(KIND_CLUSTER)"*) \
			echo "Kind cluster '$(KIND_CLUSTER)' already exists. Skipping creation." ;; \
		*) \
			echo "Creating Kind cluster '$(KIND_CLUSTER)'..."; \
			"$(KIND)" create cluster --name $(KIND_CLUSTER) --image $(KIND_NODE_IMAGE) ;; \
	esac

.PHONY: test-e2e
test-e2e: setup-test-e2e ## Run the e2e tests, then delete the Kind cluster.
	$(MAKE) test-e2e-run
	$(MAKE) cleanup-test-e2e

.PHONY: test-e2e-run
test-e2e-run: setup-test-e2e ## Run the e2e tests and keep the Kind cluster.
	KIND="$(KIND)" KIND_CLUSTER=$(KIND_CLUSTER) go test -tags=e2e ./test/e2e/ -timeout 40m -v -ginkgo.v

.PHONY: cleanup-test-e2e
cleanup-test-e2e: kind ## Tear down the Kind cluster used for e2e tests
	@"$(KIND)" delete cluster --name $(KIND_CLUSTER)

.PHONY: lint
lint: golangci-lint ## Run golangci-lint linter
	"$(GOLANGCI_LINT)" run

.PHONY: lint-fix
lint-fix: golangci-lint ## Run golangci-lint linter and perform fixes
	"$(GOLANGCI_LINT)" run --fix

.PHONY: lint-config
lint-config: golangci-lint ## Verify golangci-lint linter configuration
	"$(GOLANGCI_LINT)" config verify

.PHONY: govulncheck
govulncheck: govulncheck-tool ## Report known vulnerabilities reachable from both Go modules.
	"$(GOVULNCHECK)" ./...
	cd test/livekit/pluginfixture && "$(GOVULNCHECK)" ./...

.PHONY: helm-lint
helm-lint: helm ## Lint the Helm chart and render it with default values.
	"$(HELM)" lint --strict $(CHART_DIR)
	"$(HELM)" template openbao-config-operator $(CHART_DIR) --namespace openbao-config-operator > /dev/null

.PHONY: helm-unittest
helm-unittest: helm ## Run the chart tests with the Helm unittest plugin.
	"$(HELM)" unittest -f 'tests/*_test.yaml' $(CHART_DIR)

.PHONY: validate-manifests
validate-manifests: kustomize helm kubeconform ## Validate the kustomize and Helm output against the Kubernetes schemas.
	KUSTOMIZE="$(KUSTOMIZE)" HELM="$(HELM)" KUBECONFORM="$(KUBECONFORM)" CHART_DIR="$(CHART_DIR)" hack/chart/validate.sh

# Env: IMAGE (required, repository:tag already loaded into the kind cluster), KIND_CLUSTER (default obco-helm),
# PREVIOUS_CHART, PREVIOUS_VERSION, NAMESPACE, ARTIFACTS_DIR; see hack/chart/lifecycle.sh.
.PHONY: helm-lifecycle
helm-lifecycle: helm yq ## Package, install, upgrade from the last release, roll back and uninstall the chart on a kind cluster (deletes its CRDs).
	PATH="$(LOCALBIN):$$PATH" HELM="$(HELM)" YQ="$(YQ)" KUBECTL="$(KUBECTL)" CHART_DIR="$(CHART_DIR)" hack/chart/lifecycle.sh

##@ Build

.PHONY: build
build: manifests generate fmt vet ## Build manager binary.
	$(MANAGER_BUILD) -o bin/manager ./cmd

.PHONY: build-manager
build-manager: ## Compile the manager without regenerating or formatting source files.
	$(MANAGER_BUILD) -o bin/manager ./cmd

.PHONY: run
run: manifests generate fmt vet ## Run a controller from your host.
	go run ./cmd --leader-elect=false

.PHONY: docker-build
docker-build: ## Build docker image with the manager.
	$(CONTAINER_TOOL) build --build-arg VERSION=$(VERSION) --build-arg COMMIT=$(COMMIT) -t ${IMG} .

# --build-context builder=DIR replaces the Dockerfile's builder stage, so the image keeps the release runtime stage.
.PHONY: docker-build-host
docker-build-host: ## Build docker image from a manager compiled on the host with its Go build cache (kind e2e).
	dir="$$(mktemp -d)"; trap 'rm -rf "$$dir"' EXIT; \
	GOOS=linux $(MANAGER_BUILD) -o "$$dir/workspace/manager" ./cmd; \
	$(CONTAINER_TOOL) build --build-context builder="$$dir" --build-arg VERSION=$(VERSION) --build-arg COMMIT=$(COMMIT) -t ${IMG} .

.PHONY: docker-push
docker-push: ## Push docker image with the manager.
	$(CONTAINER_TOOL) push ${IMG}

# PLATFORMS defines the target platforms for the manager image. The Dockerfile cross-compiles on the build
# platform, so no emulation is needed. (i.e. make docker-buildx IMG=myregistry/mypoperator:0.0.1)
PLATFORMS ?= linux/amd64,linux/arm64
.PHONY: docker-buildx
docker-buildx: ## Build and push docker image for the manager for cross-platform support
	$(CONTAINER_TOOL) buildx create --name openbao-config-operator-builder
	trap '$(CONTAINER_TOOL) buildx rm openbao-config-operator-builder' EXIT; \
	$(CONTAINER_TOOL) buildx build --builder openbao-config-operator-builder --push --platform=$(PLATFORMS) --build-arg VERSION=$(VERSION) --build-arg COMMIT=$(COMMIT) --tag ${IMG} .

.PHONY: build-installer
build-installer: manifests generate kustomize ## Generate dist/install.yaml (CRDs and deployment) and dist/crds.yaml.
	mkdir -p dist
	cd config/manager && "$(KUSTOMIZE)" edit set image controller=${IMG}
	"$(KUSTOMIZE)" build config/default > dist/install.yaml
	"$(KUSTOMIZE)" build config/crd > dist/crds.yaml

##@ Release

.PHONY: release-dry-run
release-dry-run: helm yq kustomize syft grype oras ocm crane ## Build, scan, sign and verify every release artifact into .tmp/release-dryrun; pushes nothing.
	HELM="$(HELM)" YQ="$(YQ)" KUSTOMIZE="$(KUSTOMIZE)" SYFT="$(SYFT)" GRYPE="$(GRYPE)" ORAS="$(ORAS)" \
	OCM="$(OCM)" CRANE="$(CRANE)" BUILDKIT_IMAGE="$(BUILDKIT_IMAGE)" PLATFORMS="$(PLATFORMS)" hack/release/dry-run.sh

.PHONY: ocm-dry-run
ocm-dry-run: yq oras ocm crane ## Build, sign, verify and transfer the OCM component of the last release-dry-run against local registries.
	YQ="$(YQ)" ORAS="$(ORAS)" OCM="$(OCM)" CRANE="$(CRANE)" hack/ocm/dry-run.sh

.PHONY: lint-workflows
lint-workflows: actionlint ## Lint the GitHub workflows with actionlint and zizmor (zizmor from PATH or ZIZMOR).
	"$(ACTIONLINT)"
	"$${ZIZMOR:-zizmor}" --offline .github

##@ Deployment

ifndef ignore-not-found
  ignore-not-found = false
endif

.PHONY: install
install: manifests kustomize ## Install CRDs into the K8s cluster specified in ~/.kube/config.
	@out="$$( "$(KUSTOMIZE)" build config/crd 2>/dev/null || true )"; \
	if [ -n "$$out" ]; then echo "$$out" | "$(KUBECTL)" apply -f -; else echo "No CRDs to install; skipping."; fi

.PHONY: uninstall
uninstall: manifests kustomize ## Uninstall CRDs from the K8s cluster specified in ~/.kube/config. Call with ignore-not-found=true to ignore resource not found errors during deletion.
	@out="$$( "$(KUSTOMIZE)" build config/crd 2>/dev/null || true )"; \
	if [ -n "$$out" ]; then echo "$$out" | "$(KUBECTL)" delete --ignore-not-found=$(ignore-not-found) -f -; else echo "No CRDs to delete; skipping."; fi

.PHONY: deploy
deploy: manifests kustomize ## Deploy controller to the K8s cluster specified in ~/.kube/config.
	cd config/manager && "$(KUSTOMIZE)" edit set image controller=${IMG}
	"$(KUSTOMIZE)" build config/default | "$(KUBECTL)" apply -f -

.PHONY: undeploy
undeploy: kustomize ## Undeploy controller from the K8s cluster specified in ~/.kube/config. Call with ignore-not-found=true to ignore resource not found errors during deletion.
	"$(KUSTOMIZE)" build config/default | "$(KUBECTL)" delete --ignore-not-found=$(ignore-not-found) -f -

##@ Dependencies

## Location to install dependencies to
LOCALBIN ?= $(shell pwd)/bin
$(LOCALBIN):
	mkdir -p "$(LOCALBIN)"

HOST_OS = $(shell go env GOHOSTOS)
HOST_ARCH = $(shell go env GOHOSTARCH)

## Tool Binaries
KUBECTL ?= kubectl
KIND ?= $(LOCALBIN)/kind
KUSTOMIZE ?= $(LOCALBIN)/kustomize
CONTROLLER_GEN ?= $(LOCALBIN)/controller-gen
ENVTEST ?= $(LOCALBIN)/setup-envtest
GOVULNCHECK ?= $(LOCALBIN)/govulncheck
HELM ?= $(LOCALBIN)/helm
KUBECONFORM ?= $(LOCALBIN)/kubeconform
YQ ?= $(LOCALBIN)/yq
BAO ?= $(LOCALBIN)/bao
SYFT ?= $(LOCALBIN)/syft
GRYPE ?= $(LOCALBIN)/grype
ORAS ?= $(LOCALBIN)/oras
ACTIONLINT ?= $(LOCALBIN)/actionlint
OCM ?= $(LOCALBIN)/ocm
CRANE ?= $(LOCALBIN)/crane

## Tool Versions (the golangci-lint version lives in .custom-gcl.yml, which builds it)
# renovate: datasource=go depName=sigs.k8s.io/kustomize/kustomize/v5
KUSTOMIZE_VERSION ?= v5.8.3
# renovate: datasource=github-release-attachments depName=kubernetes-sigs/kustomize version=kustomize/v5.8.3
KUSTOMIZE_SHA256_linux_amd64 ?= cb9e31198d3f63b44848bd0afc4c8efc56e6cfef9c93a4a39a211940e6decd61
# renovate: datasource=go depName=sigs.k8s.io/controller-tools
CONTROLLER_TOOLS_VERSION ?= v0.23.0
# renovate: datasource=github-release-attachments depName=kubernetes-sigs/controller-tools version=v0.23.0
CONTROLLER_TOOLS_SHA256_linux_amd64 ?= 849fc06f331c18ea4dcffd3f9c7e0d8d4a51013b57bbe60bc726fc125f9784a3
# renovate: datasource=github-releases depName=kubernetes-sigs/controller-runtime
ENVTEST_TOOL_VERSION ?= v0.25.3
# renovate: datasource=github-release-attachments depName=kubernetes-sigs/controller-runtime version=v0.25.3
ENVTEST_TOOL_SHA256_linux_amd64 ?= 581fc193f1b9d1603956e59be02f3c2fd5747487396403cf021664f78ced0ebe
# renovate: datasource=go depName=sigs.k8s.io/kind
KIND_VERSION ?= v0.33.0
# renovate: datasource=github-release-attachments depName=kubernetes-sigs/kind version=v0.33.0
KIND_SHA256_linux_amd64 ?= aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
# renovate: datasource=go depName=golang.org/x/vuln
GOVULNCHECK_VERSION ?= v1.10.0
# renovate: datasource=github-releases depName=helm/helm
HELM_VERSION ?= v4.3.1
# helm publishes its archives on get.helm.sh; refresh these from helm-<version>-<os>-<arch>.tar.gz.sha256sum with the bump.
HELM_SHA256_linux_amd64 ?= 0403a88ae20913d11b10a2467b50087721fea7581736da6b9d3992f5357fe54b
HELM_SHA256_linux_arm64 ?= 8cf8f66ecbc252ac8f7f06cca68aba88508ddfde3a6a34feb1678ad1694b4f88
HELM_SHA256_darwin_arm64 ?= 6b4e61c8cd27d99e5a801e63ff25dd5c70b36875c2cd659d3e9ce6b76fc23198
# renovate: datasource=go depName=github.com/yannh/kubeconform
KUBECONFORM_VERSION ?= v0.8.0
# renovate: datasource=github-release-attachments depName=yannh/kubeconform version=v0.8.0
KUBECONFORM_SHA256_linux_amd64 ?= 9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883
# renovate: datasource=github-releases depName=mikefarah/yq
YQ_VERSION ?= v4.54.3
# renovate: datasource=github-release-attachments depName=mikefarah/yq version=v4.54.3
YQ_SHA256_linux_amd64 ?= 09a25baa0e136b8633949e03117fc82cb9e50d10910f988ef17a1305539ebce4
# renovate: datasource=github-release-attachments depName=mikefarah/yq version=v4.54.3
YQ_SHA256_linux_arm64 ?= 980de87c439acb5172707560dd137e9fe4a1628af5aaf6f33b293f04c71d4e9d
# renovate: datasource=github-release-attachments depName=mikefarah/yq version=v4.54.3
YQ_SHA256_darwin_arm64 ?= 153069933ca07d6a3a2212641a4393f198aea0c7bfc7418a4a9d11445792cd6d
# renovate: datasource=github-releases depName=openbao/openbao
BAO_VERSION ?= v2.7.3
# The *_SHA256_<os>_<arch> pins come from each release's published checksums; renovate moves them with the version.
# renovate: datasource=github-release-attachments depName=openbao/openbao version=v2.7.3
BAO_SHA256_linux_amd64 ?= 131df9a21cf3dd2dff47107110b369c9974cbdaa482bcbc723b81b3403c68ecd
# renovate: datasource=github-release-attachments depName=openbao/openbao version=v2.7.3
BAO_SHA256_linux_arm64 ?= b505b07af4206fdf0e81b747fcb7e9e63f2c2b05e26ead973cce62d0ed07d0e0
# renovate: datasource=github-release-attachments depName=openbao/openbao version=v2.7.3
BAO_SHA256_darwin_arm64 ?= 1189f85499b36c0134e8e6bf0bffe71dfe1b085ab5d223324a5bccc2a59d62f7
# renovate: datasource=github-releases depName=anchore/syft
SYFT_VERSION ?= v1.57.2
# renovate: datasource=github-release-attachments depName=anchore/syft version=v1.57.2
SYFT_SHA256_linux_amd64 ?= ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b
# renovate: datasource=github-release-attachments depName=anchore/syft version=v1.57.2
SYFT_SHA256_linux_arm64 ?= 8efe605309c98798e1ee0cffdcf8c05ca26819b4cd44c0b03650f1e963e9bdb6
# renovate: datasource=github-release-attachments depName=anchore/syft version=v1.57.2
SYFT_SHA256_darwin_arm64 ?= 38afbcc03a9d9afac2d7572432fd2c435e051e03930582ea90f4710ffb515224
# renovate: datasource=github-releases depName=anchore/grype
GRYPE_VERSION ?= v0.122.1
# renovate: datasource=github-release-attachments depName=anchore/grype version=v0.122.1
GRYPE_SHA256_linux_amd64 ?= f1ba7e2917ee1395618de20a98da0aa7c0fb1788927797651047c50502a37538
# renovate: datasource=github-release-attachments depName=anchore/grype version=v0.122.1
GRYPE_SHA256_linux_arm64 ?= 819e5be3d9516432fedb7b6b56df7306c3a16607606dfc05826eefbb00e471da
# renovate: datasource=github-release-attachments depName=anchore/grype version=v0.122.1
GRYPE_SHA256_darwin_arm64 ?= 8bbb3c01695d1e954875cf9f7403c5d3cdb652caf763867955fad520e3cd6c00
# renovate: datasource=github-releases depName=oras-project/oras
ORAS_VERSION ?= v1.4.0
# renovate: datasource=github-release-attachments depName=oras-project/oras version=v1.4.0
ORAS_SHA256_linux_amd64 ?= d8e1dce2fd8ce996f1d901845b688eb0cf505a6082897606f053825bb47935d1
# renovate: datasource=github-release-attachments depName=oras-project/oras version=v1.4.0
ORAS_SHA256_linux_arm64 ?= 0791fc200831563e498638d30e8ee8aac20ad1da2610760120fe3f770e12a8a4
# renovate: datasource=github-release-attachments depName=oras-project/oras version=v1.4.0
ORAS_SHA256_darwin_arm64 ?= 0a7f499bb28793a97bd0939de8654607e753ff6082fd72697a700868b9cdab53
# renovate: datasource=github-releases depName=rhysd/actionlint
ACTIONLINT_VERSION ?= v1.7.12
# renovate: datasource=github-release-attachments depName=rhysd/actionlint version=v1.7.12
ACTIONLINT_SHA256_linux_amd64 ?= 8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8
# renovate: datasource=github-release-attachments depName=rhysd/actionlint version=v1.7.12
ACTIONLINT_SHA256_linux_arm64 ?= 325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6
# renovate: datasource=github-release-attachments depName=rhysd/actionlint version=v1.7.12
ACTIONLINT_SHA256_darwin_arm64 ?= aba9ced2dee8d27fecca3dc7feb1a7f9a52caefa1eb46f3271ea66b6e0e6953f
# renovate: datasource=github-releases depName=open-component-model/ocm
OCM_VERSION ?= v0.56.0
# renovate: datasource=github-release-attachments depName=open-component-model/ocm version=v0.56.0
OCM_SHA256_linux_amd64 ?= 7a37e18666843a8f62f98d9f10ecf2990f7e88aa0718d2de03dea722277c34b0
# renovate: datasource=github-release-attachments depName=open-component-model/ocm version=v0.56.0
OCM_SHA256_linux_arm64 ?= 3b76fe202d0c45b6b416e6c477c9b6f16efb8ee4d7886963b58900f7796f1ad7
# renovate: datasource=github-release-attachments depName=open-component-model/ocm version=v0.56.0
OCM_SHA256_darwin_arm64 ?= 570969852c6832b8c3777cc0d749a939564885889c8443636606925ce1dddb59
# renovate: datasource=go depName=github.com/google/go-containerregistry
CRANE_VERSION ?= v0.22.1
# renovate: datasource=github-release-attachments depName=google/go-containerregistry version=v0.22.1
CRANE_SHA256_linux_amd64 ?= 0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0
# renovate: datasource=docker depName=kindest/node
KIND_NODE_IMAGE ?= kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5
# renovate: datasource=docker depName=moby/buildkit
BUILDKIT_IMAGE ?= moby/buildkit:v0.35.1@sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c
GOLANGCI_LINT_VERSION ?= $(shell awk '/^version:/ {print $$2}' .custom-gcl.yml)
GOLANGCI_LINT = $(LOCALBIN)/golangci-lint-custom-$(GOLANGCI_LINT_VERSION)

#ENVTEST_VERSION is the version of controller-runtime release branch to fetch the envtest setup script (i.e. release-0.20)
ENVTEST_VERSION ?= $(shell v='$(call gomodver,sigs.k8s.io/controller-runtime)'; \
  [ -n "$$v" ] || { echo "Set ENVTEST_VERSION manually (controller-runtime replace has no tag)" >&2; exit 1; }; \
  printf '%s\n' "$$v" | sed -E 's/^v?([0-9]+)\.([0-9]+).*/release-\1.\2/')

#ENVTEST_K8S_VERSION is the version of Kubernetes to use for setting up ENVTEST binaries (i.e. 1.31)
ENVTEST_K8S_VERSION ?= $(shell v='$(call gomodver,k8s.io/api)'; \
  [ -n "$$v" ] || { echo "Set ENVTEST_K8S_VERSION manually (k8s.io/api replace has no tag)" >&2; exit 1; }; \
  printf '%s\n' "$$v" | sed -E 's/^v?[0-9]+\.([0-9]+).*/1.\1/')

.PHONY: kustomize
kustomize: $(KUSTOMIZE) ## Download kustomize locally if necessary.
$(KUSTOMIZE): $(LOCALBIN)
ifeq ($(HOST_OS)_$(HOST_ARCH),linux_amd64)
	$(call download-tool,$(KUSTOMIZE),$(KUSTOMIZE_VERSION),https://github.com/kubernetes-sigs/kustomize/releases/download/kustomize/$(KUSTOMIZE_VERSION),kustomize_$(KUSTOMIZE_VERSION)_linux_amd64.tar.gz,$(KUSTOMIZE_SHA256_linux_amd64),kustomize)
else
	$(call go-install-tool,$(KUSTOMIZE),sigs.k8s.io/kustomize/kustomize/v5,$(KUSTOMIZE_VERSION))
endif

.PHONY: controller-gen
controller-gen: $(CONTROLLER_GEN) ## Download controller-gen locally if necessary.
$(CONTROLLER_GEN): $(LOCALBIN)
ifeq ($(HOST_OS)_$(HOST_ARCH),linux_amd64)
	$(call download-tool,$(CONTROLLER_GEN),$(CONTROLLER_TOOLS_VERSION),https://github.com/kubernetes-sigs/controller-tools/releases/download/$(CONTROLLER_TOOLS_VERSION),controller-gen-linux-amd64,$(CONTROLLER_TOOLS_SHA256_linux_amd64),)
else
	$(call go-install-tool,$(CONTROLLER_GEN),sigs.k8s.io/controller-tools/cmd/controller-gen,$(CONTROLLER_TOOLS_VERSION))
endif

.PHONY: setup-envtest
setup-envtest: envtest ## Download the binaries required for ENVTEST in the local bin directory.
	@echo "Setting up envtest binaries for Kubernetes version $(ENVTEST_K8S_VERSION)..."
	@"$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path || { \
		echo "Error: Failed to set up envtest binaries for version $(ENVTEST_K8S_VERSION)."; \
		exit 1; \
	}

.PHONY: envtest
envtest: $(ENVTEST) ## Download setup-envtest locally if necessary.
$(ENVTEST): $(LOCALBIN)
ifeq ($(HOST_OS)_$(HOST_ARCH),linux_amd64)
	$(call download-tool,$(ENVTEST),$(ENVTEST_TOOL_VERSION),https://github.com/kubernetes-sigs/controller-runtime/releases/download/$(ENVTEST_TOOL_VERSION),setup-envtest-linux-amd64,$(ENVTEST_TOOL_SHA256_linux_amd64),)
else
	$(call go-install-tool,$(ENVTEST),sigs.k8s.io/controller-runtime/tools/setup-envtest,$(ENVTEST_VERSION))
endif

.PHONY: golangci-lint
golangci-lint: $(GOLANGCI_LINT) ## Build golangci-lint with the module plugins from .custom-gcl.yml if necessary.
# Checkout timestamps change on every runner. Compare the plugin configuration by content.
$(GOLANGCI_LINT): .custom-gcl.yml | $(LOCALBIN)
	@set -e; if [ -x "$@" ] && cmp -s .custom-gcl.yml "$@.config"; then exit 0; fi; \
	tmp="$$(mktemp -d)"; trap 'rm -rf "$$tmp"' EXIT; \
	echo "Building custom golangci-lint $(GOLANGCI_LINT_VERSION) with plugins..."; \
	GOBIN="$$tmp" go install github.com/golangci/golangci-lint/v2/cmd/golangci-lint@$(GOLANGCI_LINT_VERSION); \
	"$$tmp/golangci-lint" custom --destination "$(LOCALBIN)" --name "$(notdir $(GOLANGCI_LINT))"; \
	cp .custom-gcl.yml "$@.config"

.PHONY: kind
kind: $(KIND) ## Download kind locally if necessary.
$(KIND): $(LOCALBIN)
ifeq ($(HOST_OS)_$(HOST_ARCH),linux_amd64)
	$(call download-tool,$(KIND),$(KIND_VERSION),https://github.com/kubernetes-sigs/kind/releases/download/$(KIND_VERSION),kind-linux-amd64,$(KIND_SHA256_linux_amd64),)
else
	$(call go-install-tool,$(KIND),sigs.k8s.io/kind,$(KIND_VERSION))
endif

.PHONY: govulncheck-tool
govulncheck-tool: $(GOVULNCHECK) ## Download govulncheck locally if necessary.
$(GOVULNCHECK): $(LOCALBIN)
	$(call go-install-tool,$(GOVULNCHECK),golang.org/x/vuln/cmd/govulncheck,$(GOVULNCHECK_VERSION))

.PHONY: kubeconform
kubeconform: $(KUBECONFORM) ## Download kubeconform locally if necessary.
$(KUBECONFORM): $(LOCALBIN)
ifeq ($(HOST_OS)_$(HOST_ARCH),linux_amd64)
	$(call download-tool,$(KUBECONFORM),$(KUBECONFORM_VERSION),https://github.com/yannh/kubeconform/releases/download/$(KUBECONFORM_VERSION),kubeconform-linux-amd64.tar.gz,$(KUBECONFORM_SHA256_linux_amd64),kubeconform)
else
	$(call go-install-tool,$(KUBECONFORM),github.com/yannh/kubeconform/cmd/kubeconform,$(KUBECONFORM_VERSION))
endif

.PHONY: yq
yq: $(YQ) ## Download yq locally if necessary.
$(YQ): $(LOCALBIN)
	$(call download-tool,$(YQ),$(YQ_VERSION),https://github.com/mikefarah/yq/releases/download/$(YQ_VERSION),yq_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(YQ_SHA256_$(HOST_OS)_$(HOST_ARCH)),./yq_$(HOST_OS)_$(HOST_ARCH))

.PHONY: helm
helm: $(HELM) ## Download helm locally if necessary.
$(HELM): $(LOCALBIN)
	$(call download-tool,$(HELM),$(HELM_VERSION),https://get.helm.sh,helm-$(HELM_VERSION)-$(HOST_OS)-$(HOST_ARCH).tar.gz,$(HELM_SHA256_$(HOST_OS)_$(HOST_ARCH)),$(HOST_OS)-$(HOST_ARCH)/helm)

.PHONY: bao
bao: $(BAO) ## Download the pinned OpenBao release binary locally if necessary.
$(BAO): $(LOCALBIN)
	$(call download-tool,$(BAO),$(BAO_VERSION),https://github.com/openbao/openbao/releases/download/$(BAO_VERSION),openbao_$(BAO_VERSION:v%=%)_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(BAO_SHA256_$(HOST_OS)_$(HOST_ARCH)),bao)

.PHONY: syft
syft: $(SYFT) ## Download syft locally if necessary.
$(SYFT): $(LOCALBIN)
	$(call download-tool,$(SYFT),$(SYFT_VERSION),https://github.com/anchore/syft/releases/download/$(SYFT_VERSION),syft_$(SYFT_VERSION:v%=%)_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(SYFT_SHA256_$(HOST_OS)_$(HOST_ARCH)),syft)

.PHONY: grype
grype: $(GRYPE) ## Download grype locally if necessary.
$(GRYPE): $(LOCALBIN)
	$(call download-tool,$(GRYPE),$(GRYPE_VERSION),https://github.com/anchore/grype/releases/download/$(GRYPE_VERSION),grype_$(GRYPE_VERSION:v%=%)_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(GRYPE_SHA256_$(HOST_OS)_$(HOST_ARCH)),grype)

.PHONY: oras
oras: $(ORAS) ## Download oras locally if necessary.
$(ORAS): $(LOCALBIN)
	$(call download-tool,$(ORAS),$(ORAS_VERSION),https://github.com/oras-project/oras/releases/download/$(ORAS_VERSION),oras_$(ORAS_VERSION:v%=%)_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(ORAS_SHA256_$(HOST_OS)_$(HOST_ARCH)),oras)

.PHONY: actionlint
actionlint: $(ACTIONLINT) ## Download actionlint locally if necessary.
$(ACTIONLINT): $(LOCALBIN)
	$(call download-tool,$(ACTIONLINT),$(ACTIONLINT_VERSION),https://github.com/rhysd/actionlint/releases/download/$(ACTIONLINT_VERSION),actionlint_$(ACTIONLINT_VERSION:v%=%)_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(ACTIONLINT_SHA256_$(HOST_OS)_$(HOST_ARCH)),actionlint)

# The ocm module has replace directives, so go install cannot build it.
.PHONY: ocm
ocm: $(OCM) ## Download the pinned ocm CLI release binary locally if necessary.
$(OCM): $(LOCALBIN)
	$(call download-tool,$(OCM),$(OCM_VERSION),https://github.com/open-component-model/ocm/releases/download/$(OCM_VERSION),ocm-$(OCM_VERSION:v%=%)-$(HOST_OS)-$(HOST_ARCH).tar.gz,$(OCM_SHA256_$(HOST_OS)_$(HOST_ARCH)),ocm)

.PHONY: crane
crane: $(CRANE) ## Download crane locally if necessary.
$(CRANE): $(LOCALBIN)
ifeq ($(HOST_OS)_$(HOST_ARCH),linux_amd64)
	$(call download-tool,$(CRANE),$(CRANE_VERSION),https://github.com/google/go-containerregistry/releases/download/$(CRANE_VERSION),go-containerregistry_Linux_x86_64.tar.gz,$(CRANE_SHA256_linux_amd64),crane)
else
	$(call go-install-tool,$(CRANE),github.com/google/go-containerregistry/cmd/crane,$(CRANE_VERSION))
endif

# go-install-tool will 'go install' any package with custom target and name of binary, if it doesn't exist
# $1 - target path with name of binary
# $2 - package url which can be installed
# $3 - specific version of package
# $4 - optional -ldflags, e.g. the version string a release build stamps in
define go-install-tool
@[ -f "$(1)-$(3)" ] && [ "$$(readlink -- "$(1)" 2>/dev/null)" = "$(1)-$(3)" ] || { \
set -e; \
package=$(2)@$(3) ;\
echo "Downloading $${package}" ;\
rm -f "$(1)" ;\
GOBIN="$(LOCALBIN)" go install $(if $(4),-ldflags "$(4)") $${package} ;\
mv "$(LOCALBIN)/$$(basename "$(1)")" "$(1)-$(3)" ;\
} ;\
ln -sf "$$(realpath "$(1)-$(3)")" "$(1)"
endef

# download-tool fetches a release asset, verifies it against the sha256 pinned in this Makefile (a checksum file
# of the same release can be replaced together with the tarball) and extracts one binary
# $1 - target path with name of binary
# $2 - version
# $3 - base url of the release
# $4 - asset name
# $5 - pinned sha256 of the asset
# $6 - path of the binary inside the tarball, empty for an uncompressed binary
define download-tool
@[ -f "$(1)-$(2)" ] || { \
set -e; \
[ -n "$(5)" ] || { echo "no sha256 pinned in the Makefile for $(4)" >&2; exit 1; }; \
tmp="$$(mktemp -d)"; trap 'rm -rf "$$tmp"' EXIT; \
echo "Downloading $(3)/$(4)"; \
curl -fsSLo "$$tmp/$(4)" "$(3)/$(4)"; \
echo "$(5)  $$tmp/$(4)" | shasum -a 256 -c -; \
if [ -n "$(6)" ]; then tar -xzf "$$tmp/$(4)" -C "$$tmp" "$(6)"; fi; \
chmod 755 "$$tmp/$(if $(6),$(6),$(4))"; \
mv "$$tmp/$(if $(6),$(6),$(4))" "$(1)-$(2)"; \
} ;\
ln -sf "$$(realpath "$(1)-$(2)")" "$(1)"
endef

define gomodver
$(shell go list -m -f '{{if .Replace}}{{.Replace.Version}}{{else}}{{.Version}}{{end}}' $(1) 2>/dev/null)
endef

.PHONY: lab-up lab-identity lab-authentik lab-zitadel lab-transit lab-database lab-eso lab-pki lab-ldap lab-ldap-test lab-freeipa lab-audit lab-groups lab-groups-test lab-ownership lab-rabbitmq lab-argocd lab-flux
lab-up: ## Create the disposable kind lab with TLS raft OpenBao and the operator.
	hack/lab/up.sh $(or $(LAB_PROFILE),raft)

lab-identity: ## Exercise Keycloak OIDC, JWT and group access in the local lab.
	npm ci --ignore-scripts --prefix hack/lab/browser
	hack/lab/identity-up.sh
	hack/lab/identity-test.sh
	hack/lab/identity-browser.sh
	hack/lab/keycloak-test.sh

lab-authentik: ## Exercise Authentik OIDC, JWT and tenant access in the local lab.
	npm ci --ignore-scripts --prefix hack/lab/browser
	hack/lab/provider-test.sh authentik

lab-zitadel: ## Exercise ZITADEL OIDC, JWT and tenant access in the local lab.
	npm ci --ignore-scripts --prefix hack/lab/browser
	hack/lab/provider-test.sh zitadel

lab-eso: yq ## Exercise tenant secret delivery and rotation through ESO.
	hack/lab/eso-up.sh
	hack/lab/eso-test.sh

lab-ldap: yq ## Exercise LDAP login, credentials and Keycloak federation in the kind lab.
	npm ci --ignore-scripts --prefix hack/lab/browser
	$(MAKE) lab-ldap-test

lab-ldap-test: yq
	hack/lab/plugins/up.sh
	hack/lab/plugins/test.sh
	source hack/lab/common.sh && python3 -B hack/lab/combined/exercise.py
	hack/lab/federation/test.sh
	source hack/lab/common.sh && python3 -B hack/lab/kind_coverage.py ldap

lab-freeipa: yq ## Exercise FreeIPA groups, tenant PKI and Transit with rootless Podman.
	hack/lab/freeipa/up.sh
ifeq ($(filter true,$(LAB_PLUGINS_INSTALLED) $(LAB_LDAP_INSTALLED)),)
	hack/lab/plugins/build-image.sh
	source hack/lab/common.sh && python3 -B hack/lab/plugins/rollout.py
endif
	source hack/lab/common.sh && python3 -B hack/lab/freeipa/freeipa_operator.py

lab-groups: yq ## Exercise large Keycloak group claims and nested identity policies.
	npm ci --ignore-scripts --prefix hack/lab/browser
	$(MAKE) lab-groups-test

lab-groups-test: yq
	source hack/lab/common.sh && python3 -B hack/lab/groups/exercise.py
	source hack/lab/common.sh && python3 -B hack/lab/kind_coverage.py groups

lab-rabbitmq: yq ## Verify leased broker credentials, topic permissions and revocation.
	source hack/lab/common.sh && bash hack/lab/rabbitmq/run.sh

lab-ownership: yq ## Test conflicting claims and handoff in root and child namespaces.
	source hack/lab/common.sh && python3 -B hack/lab/ownership/exercise.py

lab-audit: yq ## Verify operator-managed audit devices in the disposable lab.
	source hack/lab/common.sh && python3 -B hack/lab/audit/exercise.py

lab-pki: yq ## Issue and verify localhost certificates through cert-manager and operator PKI CRDs.
	hack/lab/pki-up.sh
	hack/lab/pki-test.sh
	source hack/lab/common.sh && python3 -B hack/lab/kind_coverage.py pki

lab-argocd: ## Test Argo CD app-of-apps delivery and OpenBao reconciliation in fresh kind.
	hack/lab/gitops/run.sh argocd

lab-flux: ## Test Flux delivery and OpenBao reconciliation in fresh kind.
	hack/lab/gitops/run.sh flux

lab-transit: ## Exercise application Transit encryption, workload ACLs, rotation and key lifecycle in the lab.
	hack/lab/transit-test.sh

DATABASE_PROFILE ?= postgresql
lab-database: helm yq ## Test real dynamic database credentials; set DATABASE_PROFILE to the database provider.
	hack/lab/database-test.sh "$(DATABASE_PROFILE)"
