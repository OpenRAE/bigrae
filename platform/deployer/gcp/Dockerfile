# syntax=mirror.gcr.io/docker/dockerfile:1

# GitHub-less GCP deployer image (#2571, ADR-070).
#
# The image is the execution unit of one published release. It holds the deploy
# and destroy commands, the installation package, the GCP scripts, the Terraform
# roots and modules, the Helm chart, the smoke script, and the pinned tools. A
# deploy that runs this image builds no images, needs no repository checkout, and
# downloads nothing from GitHub.
#
# Build context: the repository root. Dockerfile.dockerignore next to this file
# limits the context to the deploy tooling.
#
# Required build inputs:
#   --build-arg SOURCE_REVISION=<40-hex commit SHA of the release>
#   --build-context release=<directory that holds release.json>
# The release.json file is the bigrae.gcp-release.v1 manifest of the same
# revision. The build stops when the manifest is missing, is not valid, or names
# a different revision.
#
# Supply chain (ADR-037): every FROM is digest-pinned (R2). Every downloaded tool
# is verified against a SHA-256 pinned in this reviewed file before it runs (R3).
# A pin comes from the vendor's published checksum for that exact version; it is
# not fetched from the download origin at build time, so a compromised origin can
# not supply both a tampered archive and a matching checksum. A source-built tool pins the
# commit of an upstream release tag, and go.sum and the Go checksum database verify
# each module. Python dependencies install from the frozen uv lock with hash
# enforcement and wheels only (R4). Terraform verifies each provider package
# against the HashiCorp signature and the committed lock file.

# ---------------------------------------------------------------------------
# Release manifest. The release workflow replaces this stage with
# --build-context release=<directory>. A build without that context stops here.
# ---------------------------------------------------------------------------
# base image: python:3.12-slim-trixie
FROM mirror.gcr.io/library/python@sha256:423ed6ab25b1921a477529254bfeeabf5855151dc2c3141699a1bfc852199fbf AS release
RUN echo "Supply the release manifest: --build-context release=<directory with release.json>" >&2 && exit 1

# ---------------------------------------------------------------------------
# Google Cloud CLI. The official image holds a self-contained SDK with its own
# bundled Python. Only the SDK directory is copied into the runtime image.
# ---------------------------------------------------------------------------
# base image: gcr.io/google.com/cloudsdktool/google-cloud-cli:591.0.0-slim
FROM gcr.io/google.com/cloudsdktool/google-cloud-cli@sha256:98c1ee595323614b2047419ac313080c65c033d166eca1f8d642ea6925d47a25 AS gcloud

# ---------------------------------------------------------------------------
# Python dependencies. The bootstrap export of the root workspace lock (#3061)
# covers every third-party package that the commands and the GCP scripts
# import: the commands start the scripts with the same interpreter. The
# workspace packages are not exported. The first-party installation package is
# not installed here; it has no external resolution to lock or hash (same as the
# platform image). A .pth file puts it on the interpreter path, so a child process with a
# clean environment can still import it.
# ---------------------------------------------------------------------------
# base image: python3.12-trixie-slim (uv)
FROM ghcr.io/astral-sh/uv@sha256:3137a0b606f65a74ee0245f43dae219b09e8af98fc37fef20841cbceef35a646 AS python-deps
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY scripts/bootstrap/pyproject.toml scripts/bootstrap/
COPY shifter/installation/pyproject.toml shifter/installation/
RUN uv export --package bootstrap --frozen --no-dev --no-emit-workspace \
        --no-header --output-file /tmp/requirements.txt && \
    uv venv /opt/bigrae/venv --python /usr/local/bin/python3 && \
    uv pip install --python /opt/bigrae/venv/bin/python --no-cache --no-config \
        --require-hashes --only-binary :all: -r /tmp/requirements.txt && \
    echo "/opt/bigrae/lib" > /opt/bigrae/venv/lib/python3.12/site-packages/bigrae-lib.pth

# ---------------------------------------------------------------------------
# Terraform from the commit of its release tag, built with a fixed Go toolchain
# and github.com/klauspost/compress 1.20.2 (CVE-2026-116591).
# Go 1.27.5 and golang.org/x/net 0.64.0 fix CVE-2026-97044.
# Every HashiCorp build of Terraform 1.17.1 uses a Go standard library before
# 1.26.11 / 1.27.4 (CVE-2026-97054) and klauspost/compress 1.19.1. Return to the
# vendor binary when one passes the image scan without exceptions.
# ---------------------------------------------------------------------------
# base image: golang:1.27.5-trixie
FROM mirror.gcr.io/library/golang@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS terraform-source
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
ARG TERRAFORM_VERSION=1.17.1
# The commit that tag v1.17.1 points to.
ARG TERRAFORM_COMMIT=ff6329e4c2a159b46ec2b73d36bfa3d0ef6560c9
ARG KLAUSPOST_COMPRESS_VERSION=v1.20.2
ARG GOLANG_X_NET_VERSION=v0.64.0
WORKDIR /src
RUN git init -q . && \
    git fetch -q --depth 1 https://github.com/hashicorp/terraform.git \
      "refs/tags/v${TERRAFORM_VERSION}:refs/tags/v${TERRAFORM_VERSION}" && \
    test "$(git rev-parse "v${TERRAFORM_VERSION}^{commit}")" = "${TERRAFORM_COMMIT}" && \
    git checkout -q "${TERRAFORM_COMMIT}" && \
    go get "github.com/klauspost/compress@${KLAUSPOST_COMPRESS_VERSION}" && \
    go get "golang.org/x/net@${GOLANG_X_NET_VERSION}" && \
    go mod tidy && \
    go build -trimpath -ldflags "-s -w -X github.com/hashicorp/terraform/version.dev=no" -o /out/terraform . && \
    /out/terraform version | head -n 1 | grep -Fx "Terraform v${TERRAFORM_VERSION}"

# ---------------------------------------------------------------------------
# Pinned tools.
# ---------------------------------------------------------------------------
# base image: python:3.12-slim-trixie
FROM mirror.gcr.io/library/python@sha256:423ed6ab25b1921a477529254bfeeabf5855151dc2c3141699a1bfc852199fbf AS tools
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
# The vendor builds of Terraform and Trivy use a Go standard library before
# 1.27.4 (CVE-2026-97054), so both build from source: Terraform in the
# terraform-source stage above and Trivy in the trivy stage below. This stage
# collects Terraform for the provider mirror.
COPY --from=terraform-source /out/terraform /out/bin/terraform

# ---------------------------------------------------------------------------
# Terraform provider mirror. Each root initializes against its committed lock
# file (read only), and Terraform checks the HashiCorp signature of each
# provider package. The runtime image then installs providers only from this
# mirror.
# ---------------------------------------------------------------------------
FROM tools AS providers
COPY platform/terraform/gcp /opt/bigrae/platform/terraform/gcp
# Allow recovery from slow registry responses while preparing the mirror.
RUN export TF_REGISTRY_CLIENT_TIMEOUT=30 TF_REGISTRY_DISCOVERY_RETRY=3 && \
    find /opt/bigrae/platform/terraform/gcp -name .terraform.lock.hcl -printf '%h\n' | sort > /opt/bigrae/terraform-roots && \
    test -s /opt/bigrae/terraform-roots && \
    while IFS= read -r root; do \
      TF_DATA_DIR="$(mktemp -d)" && export TF_DATA_DIR && \
      /out/bin/terraform -chdir="${root}" init -backend=false -input=false -lockfile=readonly -no-color >/dev/null && \
      /out/bin/terraform -chdir="${root}" providers mirror -platform=linux_amd64 /opt/bigrae/terraform-providers && \
      rm -rf "${TF_DATA_DIR}" || exit 1; \
    done < /opt/bigrae/terraform-roots

# ---------------------------------------------------------------------------
# Build gke-gcloud-auth-plugin, kubectl, Helm, and ORAS from pinned upstream
# source with fixed Go and golang.org/x/net so the deployer scan needs no
# exceptions for them. No vendor build of the first three has golang.org/x/net
# 0.64.0 (CVE-2026-78661, CVE-2026-97044) yet. Go 1.27.5 fixes CVE-2026-97044. The ORAS v1.3.6 vendor build uses a Go standard
# library before 1.27.4 (CVE-2026-111943, CVE-2026-97054). Each stage pins the Go image and the commit of an
# upstream release tag, raises golang.org/x/net with the project's own
# dependency tooling, and go.sum and the checksum database verify each module.
# The kubectl, Helm, and ORAS stages fetch the release tag, so the Go build info
# records the release version (with +dirty) and the scan matches it. Keep the
# pins current. Return to the vendor binaries when they pass the deployer scan
# without exceptions.
# ---------------------------------------------------------------------------
# base image: golang:1.27.5-trixie
FROM mirror.gcr.io/library/golang@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS go-source
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ARG GOLANG_X_NET_VERSION=v0.64.0
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /src

FROM go-source AS gke-auth-plugin
# The commit that tag v37.1.13 points to.
ARG CLOUD_PROVIDER_GCP_COMMIT=8ee7ffa8eec98eb6e9a560a5276131516da1e359
RUN git init -q . && \
    git fetch -q --depth 1 https://github.com/kubernetes/cloud-provider-gcp.git "${CLOUD_PROVIDER_GCP_COMMIT}" && \
    git checkout -q FETCH_HEAD && \
    test "$(git rev-parse HEAD)" = "${CLOUD_PROVIDER_GCP_COMMIT}" && \
    go get "golang.org/x/net@${GOLANG_X_NET_VERSION}" && \
    tools/update_vendor.sh >/dev/null 2>&1 && \
    go build -buildvcs=false -trimpath -ldflags "-s -w" \
      -o /out/gke-gcloud-auth-plugin ./cmd/gke-gcloud-auth-plugin && \
    /out/gke-gcloud-auth-plugin --help >/dev/null

FROM go-source AS kubectl
# The commit that tag v1.34.13 points to. Kubernetes' pin-dependency and
# update-vendor scripts change the dependency; make sets the version. The
# changed dependency tree makes the reported version v1.34.13-dirty.
ARG KUBERNETES_VERSION=v1.34.13
ARG KUBERNETES_COMMIT=5bafe0f04b114c29e7bda3bd2d08919a8457b8d7
RUN apt-get update && \
    apt-get install -y --no-install-recommends jq rsync && \
    apt-get clean && rm -rf /var/lib/apt/lists/* && \
    git init -q . && \
    git fetch -q --depth 1 https://github.com/kubernetes/kubernetes.git \
      "refs/tags/${KUBERNETES_VERSION}:refs/tags/${KUBERNETES_VERSION}" && \
    test "$(git rev-parse "${KUBERNETES_VERSION}^{commit}")" = "${KUBERNETES_COMMIT}" && \
    git checkout -q "${KUBERNETES_COMMIT}" && \
    hack/pin-dependency.sh golang.org/x/net "${GOLANG_X_NET_VERSION}" >/dev/null && \
    hack/update-vendor.sh >/dev/null && \
    KUBE_GIT_VERSION="${KUBERNETES_VERSION}" KUBE_GIT_TREE_STATE=dirty KUBE_BUILD_PLATFORMS=linux/amd64 \
      make WHAT=cmd/kubectl >/dev/null && \
    install -D -m 0755 _output/local/bin/linux/amd64/kubectl /out/kubectl && \
    /out/kubectl version --client | grep -Fx "Client Version: ${KUBERNETES_VERSION}-dirty"

FROM go-source AS helm
# The commit that tag v3.22.1 points to. The Helm Makefile sets the version
# from the tag.
ARG HELM_VERSION=v3.22.1
ARG HELM_COMMIT=d6c1a0e4027caa6abc7892e7ea9f0cda7447baa3
RUN git init -q . && \
    git fetch -q --depth 1 https://github.com/helm/helm.git \
      "refs/tags/${HELM_VERSION}:refs/tags/${HELM_VERSION}" && \
    test "$(git rev-parse "${HELM_VERSION}^{commit}")" = "${HELM_COMMIT}" && \
    git checkout -q "${HELM_COMMIT}" && \
    go get "golang.org/x/net@${GOLANG_X_NET_VERSION}" && \
    go mod tidy && \
    make build && \
    install -D -m 0755 bin/helm /out/helm && \
    /out/helm version --template '{{.Version}}' | grep -Fx "${HELM_VERSION}"

FROM go-source AS trivy
# The commit that tag v0.76.2 points to. The vendor build uses a Go standard
# library before 1.27.4 (CVE-2026-97054) and klauspost/compress 1.20.1
# (CVE-2026-116591); the fixed Go toolchain and klauspost/compress 1.20.2 are the
# only changes.
ARG TRIVY_VERSION=v0.76.2
ARG TRIVY_COMMIT=3f6334d223b52188324af3b9923b4249cd206652
ARG KLAUSPOST_COMPRESS_VERSION=v1.20.2
RUN git init -q . && \
    git fetch -q --depth 1 https://github.com/aquasecurity/trivy.git \
      "refs/tags/${TRIVY_VERSION}:refs/tags/${TRIVY_VERSION}" && \
    test "$(git rev-parse "${TRIVY_VERSION}^{commit}")" = "${TRIVY_COMMIT}" && \
    git checkout -q "${TRIVY_COMMIT}" && \
    go get "github.com/klauspost/compress@${KLAUSPOST_COMPRESS_VERSION}" && \
    go get "golang.org/x/net@${GOLANG_X_NET_VERSION}" && \
    go mod tidy && \
    go build -trimpath -ldflags "-s -w -X github.com/aquasecurity/trivy/pkg/version/app.ver=${TRIVY_VERSION#v}" \
      -o /out/trivy ./cmd/trivy && \
    /out/trivy --version | head -n 1 | grep -Fx "Version: ${TRIVY_VERSION#v}"

FROM go-source AS oras
# The commit that tag v1.3.6 points to. The ORAS Makefile sets the version
# from the tag. The fixed Go toolchain is the only change.
ARG ORAS_VERSION=v1.3.6
ARG ORAS_COMMIT=9b1fc815f6b7fba743f08b9b5c5846639cc11d3c
RUN git init -q . && \
    git fetch -q --depth 1 https://github.com/oras-project/oras.git \
      "refs/tags/${ORAS_VERSION}:refs/tags/${ORAS_VERSION}" && \
    test "$(git rev-parse "${ORAS_VERSION}^{commit}")" = "${ORAS_COMMIT}" && \
    git checkout -q "${ORAS_COMMIT}" && \
    make build-linux-amd64 >/dev/null && \
    install -D -m 0755 bin/linux/amd64/oras /out/oras && \
    /out/oras version | grep -Fx "Version:        ${ORAS_VERSION#v}"

# ---------------------------------------------------------------------------
# Runtime image.
# ---------------------------------------------------------------------------
# base image: python:3.12-slim-trixie
FROM mirror.gcr.io/library/python@sha256:423ed6ab25b1921a477529254bfeeabf5855151dc2c3141699a1bfc852199fbf AS deployer
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ARG SOURCE_REVISION=""
ARG SOURCE_REPOSITORY_URL=""
ARG GCLOUD_VERSION=591.0.0
LABEL maintainer="Shifter maintainers" \
      org.opencontainers.image.title="bigrae-gcp-deployer" \
      org.opencontainers.image.description="GitHub-less GCP deploy, release-scan, smoke, and destroy commands for one BigRAE release" \
      org.opencontainers.image.source="${SOURCE_REPOSITORY_URL}" \
      org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.authors="Shifter maintainers"

# Apply the Debian security updates, add jq for the smoke script, and create the
# non-root user. openssl and bash come with the base image.
RUN apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends ca-certificates jq && \
    apt-get clean && rm -rf /var/lib/apt/lists/* && \
    groupadd --gid 10001 bigrae && \
    useradd --uid 10001 --gid bigrae --create-home --shell /bin/bash bigrae

COPY --from=gcloud /usr/lib/google-cloud-sdk /opt/google-cloud-sdk
COPY --from=gke-auth-plugin /out/gke-gcloud-auth-plugin /opt/google-cloud-sdk/bin/gke-gcloud-auth-plugin

# Remove pip from the base Python and from the bundled Python of the SDK. The
# image installs its dependencies at build time and runs no package manager.
# The vendored packages of these pip copies carry known findings. Remove the
# optional gcloud-crc32c helper too: every vendor build uses a Go standard
# library before 1.27.4 (CVE-2026-97054), and gcloud storage computes CRC32C
# without it. Restore it when a vendor build passes the scan.
RUN python3 -m pip uninstall --yes --no-input pip && \
    find /opt/google-cloud-sdk/platform/bundledpythonunix -depth -path '*/site-packages/*' -type d \
      \( -name pip -o -name 'pip-*.dist-info' \) -exec rm -rf {} + && \
    rm -f /opt/google-cloud-sdk/platform/bundledpythonunix/bin/pip* && \
    test -z "$(find /usr/local/lib /opt/google-cloud-sdk/platform/bundledpythonunix -path '*/site-packages/pip' -print -quit)" && \
    rm -f /opt/google-cloud-sdk/bin/gcloud-crc32c && \
    test ! -e /opt/google-cloud-sdk/bin/gcloud-crc32c
COPY --from=tools /out/bin/ /usr/local/bin/
COPY --from=kubectl /out/kubectl /usr/local/bin/kubectl
COPY --from=helm /out/helm /usr/local/bin/helm
COPY --from=oras /out/oras /usr/local/bin/oras
COPY --from=trivy /out/trivy /usr/local/bin/trivy
COPY --from=python-deps /opt/bigrae/venv /opt/bigrae/venv
COPY --from=providers /opt/bigrae/terraform-providers /opt/bigrae/terraform-providers
COPY --from=providers /opt/bigrae/terraform-roots /opt/bigrae/terraform-roots

# Deploy tooling, in the repository layout. get_repo_root() in
# scripts/bootstrap/bootstrap_core.py resolves to /opt/bigrae.
COPY shifter/installation /opt/bigrae/lib/installation
COPY shifter/shifter_platform/shared/__init__.py /opt/bigrae/lib/shared/__init__.py
COPY shifter/shifter_platform/shared/contracts/__init__.py /opt/bigrae/lib/shared/contracts/__init__.py
COPY shifter/shifter_platform/shared/contracts/mission_control_lease /opt/bigrae/lib/shared/contracts/mission_control_lease
COPY shifter/shifter_platform/shared/contracts/gcp_range_telemetry /opt/bigrae/lib/shared/contracts/gcp_range_telemetry
COPY shifter/shifter_platform/shared/contracts/gcp_native_identity /opt/bigrae/lib/shared/contracts/gcp_native_identity
COPY scripts/bootstrap /opt/bigrae/scripts/bootstrap
COPY scripts/gcp /opt/bigrae/scripts/gcp
COPY scripts/check_tf_gcp_wif_trust/_resolved_plan.py /opt/bigrae/scripts/check_tf_gcp_wif_trust/_resolved_plan.py
COPY scripts/smoke-test-gcp.sh /opt/bigrae/scripts/smoke-test-gcp.sh
COPY platform/terraform/gcp /opt/bigrae/platform/terraform/gcp
COPY platform/charts/shifter /opt/bigrae/platform/charts/shifter
COPY .trivyignore.yaml /opt/bigrae/.trivyignore.yaml
COPY platform/deployer/gcp/terraform.tfrc /opt/bigrae/terraform.tfrc
COPY --from=release release.json /opt/bigrae/release.json

ENV PATH=/opt/bigrae/venv/bin:/opt/google-cloud-sdk/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/home/bigrae \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TF_CLI_CONFIG_FILE=/opt/bigrae/terraform.tfrc \
    CHECKPOINT_DISABLE=1 \
    CLOUDSDK_COMPONENT_MANAGER_DISABLE_UPDATE_CHECK=1 \
    BIGRAE_RELEASE_MANIFEST=/opt/bigrae/release.json \
    BIGRAE_SOURCE_REVISION=${SOURCE_REVISION}

# Drop privileges. A numeric UID:GID lets an admission controller with
# runAsNonRoot verify the user without a name lookup. Any user can use the
# working directory, so an operator can also run the image with --user and the
# own gcloud credentials of that user.
USER 10001:10001
WORKDIR /tmp

# Build checks, with no network:
# - the gcloud SDK version equals GCLOUD_VERSION;
# - the release manifest is valid and names SOURCE_REVISION;
# - each Terraform root initializes from the provider mirror, with no lock file
#   change and no write to the image;
# - the command line loads.
RUN --network=none \
    test "$(cat /opt/google-cloud-sdk/VERSION)" = "${GCLOUD_VERSION}" && \
    python -c 'import os, sys; from pathlib import Path; from installation.gcp_release import load_release_manifest; manifest = load_release_manifest(Path(os.environ["BIGRAE_RELEASE_MANIFEST"])); sys.exit(None if manifest.source_revision == os.environ["BIGRAE_SOURCE_REVISION"] else "the release manifest names another source revision")' && \
    while IFS= read -r root; do \
      TF_DATA_DIR="$(mktemp -d)" && export TF_DATA_DIR && \
      terraform -chdir="${root}" init -backend=false -input=false -lockfile=readonly -no-color >/dev/null && \
      rm -rf "${TF_DATA_DIR}" || exit 1; \
    done < /opt/bigrae/terraform-roots && \
    python /opt/bigrae/scripts/bootstrap/deploy.py gcp-deploy --help >/dev/null

# The deployer runs one command and exits. It is not a service, so it has no
# health check.
HEALTHCHECK NONE

ENTRYPOINT ["/opt/bigrae/venv/bin/python", "/opt/bigrae/scripts/bootstrap/deploy.py"]
CMD ["--help"]
