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
# renovate: datasource=github-releases depName=kyverno/chainsaw
CHAINSAW_VERSION ?= v0.2.15
# renovate: datasource=github-release-attachments depName=kyverno/chainsaw version=v0.2.15
CHAINSAW_SHA256_linux_amd64 ?= 295d226c89f126c0a97775d364be149f47a810c8a3f9829ee410583d0c1abe3c
# renovate: datasource=github-release-attachments depName=kyverno/chainsaw version=v0.2.15
CHAINSAW_SHA256_linux_arm64 ?= fecf5f3ea74d11da2cd5d95a4c016d5d2543cbc4844ce21adf5e727e7ffd9e44
# renovate: datasource=github-release-attachments depName=kyverno/chainsaw version=v0.2.15
CHAINSAW_SHA256_darwin_amd64 ?= ddb56002ff8c6265f55ec40c82eb0ef0dddec5127dd12d4fc5e7953453481f4b
# renovate: datasource=github-release-attachments depName=kyverno/chainsaw version=v0.2.15
CHAINSAW_SHA256_darwin_arm64 ?= 502bef17dd822217e82590e9ccf01c1e26a56b3fa34a835789b9af73e82a169a
# renovate: datasource=go depName=golang.org/x/vuln
GOVULNCHECK_VERSION ?= v1.11.0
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
YQ_VERSION ?= v4.55.1
# renovate: datasource=github-release-attachments depName=mikefarah/yq version=v4.55.1
YQ_SHA256_linux_amd64 ?= 9712220c831772cd6f82598900dafb30542ba525d0345d8b0b7eda5fe7bd12ee
# renovate: datasource=github-release-attachments depName=mikefarah/yq version=v4.55.1
YQ_SHA256_linux_arm64 ?= 8c6ab9c3986a59dc25ae18ae26218e06f8195539879057cc1455acaaf197e9c0
# renovate: datasource=github-release-attachments depName=mikefarah/yq version=v4.55.1
YQ_SHA256_darwin_arm64 ?= b8c0e95c66cded646e0134db292be83b7b2f065478d19247eedc7352aaa20b0a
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
BUILDKIT_IMAGE ?= moby/buildkit:v0.35.2@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c
