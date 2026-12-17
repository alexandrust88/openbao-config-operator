# Image URL to use all building/pushing image targets
IMG ?= controller:latest

VERSION ?= $(shell git describe --tags --always --dirty 2>/dev/null || echo dev)
COMMIT ?= $(shell git rev-parse --verify -q HEAD 2>/dev/null || echo unknown)
LDFLAGS ?= -s -w -buildid= -X main.version=$(VERSION) -X main.commit=$(COMMIT)
MANAGER_OUTPUT ?= bin/manager
MANAGER_BUILD = CGO_ENABLED=0 go build -mod=readonly -trimpath -buildvcs=false -ldflags "$(LDFLAGS)"

CHART_DIR ?= charts/openbao-config-operator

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
	KUBEBUILDER_ASSETS="$(shell "$(ENVTEST)" use $(ENVTEST_K8S_VERSION) --bin-dir "$(LOCALBIN)" -p path)" go test $$(go list ./... | grep -v -e /test/integration) -race -coverprofile cover.out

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

KIND_CLUSTER ?= openbao-config-operator-test-e2e

create_kind_cluster = "$(KIND)" create cluster --name "$(KIND_CLUSTER)" --image "$(KIND_NODE_IMAGE)"

.PHONY: create-test-e2e
create-test-e2e: kind
	$(create_kind_cluster)

.PHONY: setup-test-e2e
setup-test-e2e: kind ## Set up a kind cluster for e2e tests if it does not exist.
	@clusters=$$("$(KIND)" get clusters) || exit 1; \
	if ! grep -Fxq -- "$(KIND_CLUSTER)" <<< "$$clusters"; then \
		$(create_kind_cluster) && hack/ci/kind-mirror.sh "$(KIND_CLUSTER)"; \
	fi

.PHONY: test-e2e
test-e2e: kind helm yq chainsaw ## Run Chainsaw on a disposable kind cluster, including cleanup on failure.
	@$(create_kind_cluster) || exit 1; \
	trap '"$(KIND)" delete cluster --name "$(KIND_CLUSTER)" || exit 1' EXIT; \
	hack/ci/kind-mirror.sh "$(KIND_CLUSTER)" && \
	KIND="$(KIND)" KIND_CLUSTER="$(KIND_CLUSTER)" HELM="$(HELM)" hack/e2e/run.sh

.PHONY: test-e2e-run
test-e2e-run: setup-test-e2e helm yq chainsaw ## Run Chainsaw and keep the kind cluster.
	KIND="$(KIND)" KIND_CLUSTER="$(KIND_CLUSTER)" HELM="$(HELM)" hack/e2e/run.sh

.PHONY: cleanup-test-e2e
cleanup-test-e2e: kind ## Tear down the Kind cluster used for e2e tests
	@"$(KIND)" delete cluster --name "$(KIND_CLUSTER)"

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
# NAMESPACE, ARTIFACTS_DIR; see hack/chart/lifecycle.sh.
.PHONY: helm-lifecycle
helm-lifecycle: kind helm yq chainsaw ## Package, install, upgrade from the last release, roll back and uninstall the chart on a kind cluster (deletes its CRDs).
	PATH="$(LOCALBIN):$$PATH" HELM="$(HELM)" YQ="$(YQ)" KUBECTL="$(KUBECTL)" CHART_DIR="$(CHART_DIR)" hack/chart/lifecycle.sh

##@ Build

.PHONY: build
build: manifests generate fmt vet ## Build manager binary.
	$(MANAGER_BUILD) -o "$(MANAGER_OUTPUT)" ./cmd

.PHONY: build-manager
build-manager: ## Compile the manager without regenerating or formatting source files.
	$(MANAGER_BUILD) -o "$(MANAGER_OUTPUT)" ./cmd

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
	$(CONTAINER_TOOL) buildx create --name openbao-config-operator-builder --driver docker-container --driver-opt "image=$(BUILDKIT_IMAGE)"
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
CHAINSAW ?= $(LOCALBIN)/chainsaw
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

include inventory/tools.mk

# Recheck the requested pin even when a previously linked binary is newer than its directory.
.PHONY: $(CHAINSAW) $(HELM) $(BAO) $(SYFT) $(GRYPE) $(ORAS) $(ACTIONLINT) $(OCM) $(YQ)
ifeq ($(HOST_OS)-$(HOST_ARCH),linux-amd64)
.PHONY: $(KUSTOMIZE) $(CONTROLLER_GEN) $(ENVTEST) $(KIND) $(KUBECONFORM) $(CRANE)
endif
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

# Schema lint alone misses duplicate fields in expanded step templates.
CHAINSAW_DIRS ?= test
.PHONY: chainsaw-lint
chainsaw-lint: chainsaw ## Validate all kind suites with the runtime loader without executing them.
	@set -e; out=$$(mktemp -d); trap 'rm -rf -- "$$out"' EXIT; \
	"$(CHAINSAW)" lint configuration -f test/kind/.chainsaw.yaml; \
	"$(CHAINSAW)" test --no-cluster --exclude-test-regex '.*' --config test/kind/.chainsaw.yaml --report-path "$$out" $(CHAINSAW_DIRS); \
	find $(CHAINSAW_DIRS) -name chainsaw-test.yaml -print0 | xargs -0 -n1 "$(CHAINSAW)" lint test -f

.PHONY: chainsaw
chainsaw: $(CHAINSAW) ## Download the pinned Chainsaw CLI for kind regression tests.
$(CHAINSAW): $(LOCALBIN)
	$(call download-tool,$(CHAINSAW),$(CHAINSAW_VERSION),https://github.com/kyverno/chainsaw/releases/download/$(CHAINSAW_VERSION),chainsaw_$(HOST_OS)_$(HOST_ARCH).tar.gz,$(CHAINSAW_SHA256_$(HOST_OS)_$(HOST_ARCH)),chainsaw)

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

# download-tool fetches a release asset, verifies it against the sha256 pinned in inventory/tools.mk (a checksum file
# of the same release can be replaced together with the tarball) and extracts one binary
# $1 - target path with name of binary
# $2 - version
# $3 - base url of the release
# $4 - asset name
# $5 - pinned sha256 of the asset
# $6 - path of the binary inside the tarball, empty for an uncompressed binary
define download-tool
@set -e; \
[[ "$(5)" =~ ^[0-9a-f]{64}$$ ]] || { echo "no sha256 pinned in inventory/tools.mk for $(4)" >&2; exit 1; }; \
cached="$(1)-$(2)-$(5)"; \
[ -f "$$cached" ] || { \
tmp="$$(mktemp -d)"; trap 'rm -rf "$$tmp"' EXIT; \
echo "Downloading $(3)/$(4)"; \
curl -fsSLo "$$tmp/$(4)" "$(3)/$(4)"; \
echo "$(5)  $$tmp/$(4)" | shasum -a 256 -c -; \
if [ -n "$(6)" ]; then tar -xzf "$$tmp/$(4)" -C "$$tmp" "$(6)"; fi; \
chmod 755 "$$tmp/$(if $(6),$(6),$(4))"; \
mv "$$tmp/$(if $(6),$(6),$(4))" "$$cached"; \
} ;\
ln -sf "$$(realpath "$$cached")" "$(1)"
endef

define gomodver
$(shell go list -m -f '{{if .Replace}}{{.Replace.Version}}{{else}}{{.Version}}{{end}}' $(1) 2>/dev/null)
endef

.PHONY: lab-up lab-browser lab-identity lab-authentik lab-zitadel lab-transit lab-database lab-eso lab-pki lab-ldap lab-freeipa lab-audit lab-groups lab-ownership lab-rabbitmq lab-argocd lab-flux
lab-up: ## Create the disposable kind lab with TLS raft OpenBao and the operator.
	hack/lab/up.sh $(or $(LAB_PROFILE),raft)

lab-browser:
ifneq ($(LAB_BROWSER_READY),true)
	npm ci --ignore-scripts --prefix hack/lab/browser
endif

lab-identity: lab-browser ## Exercise Keycloak OIDC, JWT and group access in the local lab.
lab-authentik: lab-browser ## Exercise Authentik OIDC, JWT and tenant access in the local lab.
lab-zitadel: lab-browser ## Exercise ZITADEL OIDC, JWT and tenant access in the local lab.
lab-eso: ## Exercise tenant secret delivery and rotation through ESO.
lab-ldap: lab-browser ## Exercise LDAP login, credentials and Keycloak federation in the kind lab.
lab-freeipa: ## Exercise FreeIPA groups, tenant PKI and Transit with rootless Podman.
lab-groups: lab-browser ## Exercise large Keycloak group claims and nested identity policies.
lab-rabbitmq: ## Verify leased broker credentials, topic permissions and revocation.
lab-ownership: ## Test conflicting claims and handoff in root and child namespaces.
lab-audit: ## Verify operator-managed audit devices in the disposable lab.
lab-pki: ## Issue and verify localhost certificates through cert-manager and operator PKI CRDs.
lab-identity lab-eso lab-ldap lab-freeipa lab-groups lab-rabbitmq lab-ownership lab-audit lab-pki lab-transit: yq chainsaw
	hack/lab/chainsaw.sh $(@:lab-%=%)

lab-authentik lab-zitadel: yq chainsaw
	LAB_PROVIDER="$(@:lab-%=%)" hack/lab/chainsaw.sh provider

lab-argocd: chainsaw ## Test Argo CD app-of-apps delivery and OpenBao reconciliation in fresh kind.
	hack/lab/gitops/run.sh argocd

lab-flux: chainsaw ## Test Flux delivery and OpenBao reconciliation in fresh kind.
	hack/lab/gitops/run.sh flux

lab-transit: ## Exercise application Transit encryption, workload ACLs, rotation and key lifecycle in the lab.

DATABASE_PROFILE ?= postgresql
lab-database: helm yq chainsaw ## Test real dynamic database credentials; set DATABASE_PROFILE to the database provider.
	DATABASE_PROFILE="$(DATABASE_PROFILE)" hack/lab/chainsaw.sh database

.PHONY: inventory
inventory: ## List shared pins, action and image references, and variable locations as JSON.
	@python3 hack/ci/inventory.py
