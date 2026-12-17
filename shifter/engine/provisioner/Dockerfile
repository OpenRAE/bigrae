# Provisioner image.
#
# Build context: the repository root, so that the build can read the root
# workspace uv.lock (#3061). Dockerfile.dockerignore next to this file limits
# the context to the files that the build copies.

# ---------------------------------------------------------------------------
# Terraform from the commit of its release tag, built with a fixed Go toolchain
# and github.com/klauspost/compress 1.20.2 (CVE-2026-116591). `go mod edit` pins
# the version, `go mod download` records its checksum-database hash in go.sum,
# and `go build` uses the default read-only module mode, so no other module
# version can change.
# Every HashiCorp build of Terraform 1.17.1 uses a Go standard library before
# 1.27.5 (CVE-2026-97054, CVE-2026-97044), klauspost/compress 1.19.1, and
# golang.org/x/net 0.62.0 (CVE-2026-97044). golang.org/x/net 0.64.0 requires the
# other pinned golang.org/x versions; the read-only build needs each one in go.mod.
# Return to the vendor binary when one passes the image scan without exceptions.
# ---------------------------------------------------------------------------
# base image: golang:1.27.5-trixie
FROM golang@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS terraform-source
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
    go mod edit -require="github.com/klauspost/compress@${KLAUSPOST_COMPRESS_VERSION}" \
      -require="golang.org/x/net@${GOLANG_X_NET_VERSION}" \
      -require=golang.org/x/crypto@v0.60.0 -require=golang.org/x/mod@v0.42.0 \
      -require=golang.org/x/sync@v0.25.0 -require=golang.org/x/sys@v0.50.0 \
      -require=golang.org/x/telemetry@v0.0.0-20261009151841-97e8ea77aa2a \
      -require=golang.org/x/term@v0.48.0 -require=golang.org/x/text@v0.44.0 \
      -require=golang.org/x/tools@v0.52.0 && \
    go mod download github.com/klauspost/compress golang.org/x/net golang.org/x/crypto golang.org/x/mod \
      golang.org/x/sync golang.org/x/sys golang.org/x/telemetry golang.org/x/term golang.org/x/text \
      golang.org/x/tools && \
    go build -trimpath -ldflags "-s -w -X github.com/hashicorp/terraform/version.dev=no" -o /out/terraform . && \
    /out/terraform version | head -n 1 | grep -Fx "Terraform v${TERRAFORM_VERSION}"

# ---------------------------------------------------------------------------
# Python dependency export (#3060). The root workspace uv.lock (#3061) is the
# only dependency lock. Export the provisioner member without dependency groups
# or workspace packages to a hash-pinned requirements file. A frozen export reads the lock and does not resolve, so it needs only
# the root files and the provisioner pyproject.toml. Only the requirements file
# enters the runtime stage; uv does not.
# ---------------------------------------------------------------------------
# base image: python3.12-trixie-slim (uv)
FROM ghcr.io/astral-sh/uv@sha256:3137a0b606f65a74ee0245f43dae219b09e8af98fc37fef20841cbceef35a646 AS python-requirements
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY shifter/engine/provisioner/pyproject.toml shifter/engine/provisioner/
RUN uv export --package provisioner --frozen --no-emit-workspace --no-default-groups \
        --no-dev --output-file requirements.txt

# base image: python:3.12-slim-trixie
FROM python@sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea

# Image metadata. `maintainer` is the label SonarCloud docker:S7028 requires;
# the org.opencontainers.image.* labels are the modern OCI equivalents.
# CI sets the source URL from the running repository (ADR-069).
# A local build leaves the label empty.
ARG SOURCE_REPOSITORY_URL=""
LABEL maintainer="Shifter maintainers" \
      org.opencontainers.image.title="shifter-provisioner" \
      org.opencontainers.image.description="Shifter engine provisioner (Terraform range provisioning)" \
      org.opencontainers.image.source="${SOURCE_REPOSITORY_URL}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.authors="Shifter maintainers"

# Terraform CLI, built from source in the terraform-source stage above. The
# provisioner is Terraform-based; it never imports Pulumi or shells out to the
# Pulumi CLI, so no Pulumi binary is installed (removing it also drops the
# go-git CVE it embedded).
COPY --from=terraform-source /out/terraform /usr/local/bin/terraform

# kubectl and the KubeVirt `virt` plugin (virtctl, installed as `kubectl-virt`)
# drive GDC VM Runtime guest start/stop for range pause/resume (issue #614,
# gdc.vm_runtime.assets.run_power_operation). Both are installed ONLY when
# INSTALL_KUBEVIRT=true (GDC deployments). The default GCE range backend never
# invokes them (GCE pause/resume uses the Compute API, and the provisioner uses
# the Kubernetes Python client), so the default image omits both — no GDC tooling
# and no unused kubectl CVE surface on the default path (#2610).
# KubeVirt publishes no release checksums file, so virtctl integrity is verified
# against the pinned VIRTCTL_SHA256 digest (of virtctl-${KUBEVIRT_VERSION}-linux-amd64)
# rather than a non-existent upstream CHECKSUMS asset. KUBEVIRT_VERSION tracks the
# deployed GDC VM Runtime version; bump VIRTCTL_SHA256 in lockstep.
ARG KUBECTL_VERSION=v1.37.2
ARG KUBEVIRT_VERSION=v1.4.0
ARG INSTALL_KUBEVIRT=false
ARG VIRTCTL_SHA256=ebc167273e40a295721c61d04c4458fa8f037c5a00b347dbb4f5456a02ce4e7a

# Single root-stage RUN: install build tools, terraform, create the non-root
# runtime user with its writable plugin-cache dir, and create the writable
# Terraform workspace mount point.
# Keeping these in one layer satisfies docker:S7031 (no consecutive RUNs).
# --create-home gives Terraform a writable HOME for plugin caches.
# --no-install-recommends keeps the image lean (docker:S6500); ca-certificates is
# listed explicitly because it is only a curl "recommends", and the HTTPS
# downloads below need the trust store.
RUN apt-get update && \
    # Apply available Debian security updates to the base-OS packages before
    # installing tooling. This clears the fixable HIGH/CRITICAL base-image CVEs
    # that the Trivy exact-release gate scans (openssl, util-linux family,
    # perl-base, libpcre2, libsqlite3, gzip, …) even when the pinned base digest
    # predates the latest Debian point release. Hygiene (apt-get clean + rm of
    # /var/lib/apt/lists) still runs at the end of this RUN.
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends ca-certificates curl openssh-client unzip && \
    # One HTTPS-only download helper with retries, as in the deployer and
    # guacamole-client Dockerfiles: fetch <output file> <URL>.
    fetch() { \
      local out="$1" url="$2"; \
      curl --proto '=https' --retry 5 --retry-delay 3 --retry-all-errors --connect-timeout 20 -fsSL \
        -o "${out}" "${url}"; \
    } && \
    terraform version | head -n 1 | grep -Fx "Terraform v1.17.1" && \
    # Install kubectl and the KubeVirt virt plugin (virtctl) as kubectl-virt ONLY
    # for GDC VM Runtime deployments (INSTALL_KUBEVIRT=true). kubectl is verified
    # against dl.k8s.io's published hash. KubeVirt publishes no release checksums
    # file, so virtctl is verified against the pinned VIRTCTL_SHA256 digest. The
    # default GCE backend skips this entirely.
    if [ "${INSTALL_KUBEVIRT}" = "true" ]; then \
      fetch kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" && \
      fetch kubectl.sha256 "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl.sha256" && \
      echo "$(cat kubectl.sha256)  kubectl" | sha256sum -c - && \
      install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl && \
      rm kubectl kubectl.sha256 && \
      # Exercise kubectl offline (it resolves kubectl-* plugins from PATH).
      kubectl version --client >/dev/null && \
      fetch "virtctl-${KUBEVIRT_VERSION}-linux-amd64" \
        "https://github.com/kubevirt/kubevirt/releases/download/${KUBEVIRT_VERSION}/virtctl-${KUBEVIRT_VERSION}-linux-amd64" && \
      echo "${VIRTCTL_SHA256}  virtctl-${KUBEVIRT_VERSION}-linux-amd64" | sha256sum -c - && \
      install -o root -g root -m 0755 "virtctl-${KUBEVIRT_VERSION}-linux-amd64" /usr/local/bin/kubectl-virt && \
      rm "virtctl-${KUBEVIRT_VERSION}-linux-amd64" && \
      kubectl-virt help >/dev/null; \
    fi && \
    apt-get clean && rm -rf /var/lib/apt/lists/* && \
    # Create non-root user matching shifter_platform's appuser:10001 / appgroup:10001.
    groupadd --gid 10001 appgroup && \
    useradd --uid 10001 --gid appgroup --create-home --shell /bin/bash appuser && \
    mkdir -p /home/appuser/.terraform.d/plugin-cache && \
    chown -R appuser:appgroup /home/appuser && \
    # Pre-create the Terraform workspace path. AWS ECS/Fargate runs this image
    # as UID 10001 on the task's ephemeral writable layer; GKE-style deployers
    # may also mount an emptyDir here. terraform_base stages module sources
    # under this path per request (issue #1103).
    mkdir -p /var/run/provisioner/workspace && \
    chown -R appuser:appgroup /var/run/provisioner

# Install Python dependencies from the hash-pinned uv.lock export (ADR-037-R4).
# `--require-hashes` makes pip refuse any artifact whose hash is not listed.
WORKDIR /app
COPY --from=python-requirements /src/requirements.txt ./
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements.txt

# First-party installation config on PYTHONPATH — the same pattern as
# shifter_platform/Dockerfile.
# `config.resolve_cloud_provider` validates CLOUD_PROVIDER against
# installation.registry (PLAT-2005), which needs pydantic; pydantic is a declared
# provisioner runtime dependency, installed above.
COPY shifter/installation /opt/shifter-libs/installation
COPY shifter/shifter_adapter_sdk /opt/shifter-libs/shifter_adapter_sdk

# Django-free platform contract package used by the provisioner runtime (#2869).
# Copy only the inert parent initializer and `shared.contracts` so portal-only
# Django modules never enter the provisioner image.
COPY shifter/shifter_platform/shared/__init__.py /opt/shifter-libs/shared/__init__.py
COPY shifter/shifter_platform/shared/contracts /opt/shifter-libs/shared/contracts

# Copy provisioner code as root-owned, immutable image content. The runtime
# user does NOT own /app — Terraform writes go to TERRAFORM_WORKSPACE_DIR
# (terraform_base._stage_workspace) so a process compromise cannot tamper
# with application code at runtime (issue #1103, follow-up to #950).
COPY shifter/engine/provisioner/ .

# Bake the Terraform provider packages needed by the runtime range/NGFW
# modules. Provisioner tasks run in private subnets without public Terraform
# Registry egress, so terraform init must use this filesystem mirror instead
# of resolving providers at runtime.
RUN mkdir -p /opt/terraform-providers && \
    terraform -chdir=terraform/modules/range providers mirror /opt/terraform-providers && \
    terraform -chdir=terraform/modules/ngfw providers mirror /opt/terraform-providers && \
    terraform -chdir=terraform/modules/registered-gcp-project providers mirror /opt/terraform-providers && \
    chown -R root:root /opt/terraform-providers

# Set HOME explicitly so Terraform finds the writable cache/config
# directories created above (Docker's USER directive does not adjust HOME).
# TERRAFORM_WORKSPACE_DIR documents the writable workspace contract; deployers
# that add a mounted writable volume must mount it at this path so
# terraform_base can stage modules and write `.terraform/`,
# `.terraform.lock.hcl`, and `terraform.tfvars.json`.
# KUBECACHEDIR points kubectl's discovery cache at the writable /tmp mount so
# the GDC VM Runtime `kubectl virt` power op works under a read-only root
# filesystem (issue #614); kubectl creates the directory on first use.
ENV HOME=/home/appuser \
    TF_PLUGIN_CACHE_DIR=/home/appuser/.terraform.d/plugin-cache \
    TF_CLI_CONFIG_FILE=/app/terraform.tfrc \
    TERRAFORM_WORKSPACE_DIR=/var/run/provisioner/workspace \
    KUBECACHEDIR=/tmp/.kube-cache \
    PYTHONPATH=/opt/shifter-libs

# Drop privileges before invoking Terraform. Numeric UID:GID is used
# (instead of `USER appuser`) so Kubernetes admission controllers running with
# `runAsNonRoot: true` can verify the user is non-root without resolving names.
USER 10001:10001

# The provisioner runs one Kubernetes Job and exits. It is not a service, so
# it has no health check.
HEALTHCHECK NONE
# Entrypoint receives operation as argument
ENTRYPOINT ["python", "main.py"]
