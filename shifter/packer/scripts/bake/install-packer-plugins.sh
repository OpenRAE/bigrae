#!/bin/bash
# Install the pinned Packer plugins from release archives with a known SHA-256.
#
# Usage: install-packer-plugins.sh [lock-file]
#
# For each line of the lock file (default: shifter/packer/packer-plugins.lock),
# download the linux_amd64 archive from releases.hashicorp.com, refuse it unless
# its SHA-256 matches, and install the plugin binary with `packer plugins install
# -path`. Packer then finds the exact required_plugins version installed, and
# `packer init` downloads nothing.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCK="${1:-${SCRIPT_DIR}/../../packer-plugins.lock}"
RELEASES="https://releases.hashicorp.com"
PACKER="${PACKER:-packer}"
LOCK_NAME="$(basename "${LOCK}")"

if [[ "$(uname -s)/$(uname -m)" != "Linux/x86_64" ]]; then
  echo "::error::packer-plugins.lock pins linux_amd64 archives only" >&2
  exit 1
fi

WORK="$(mktemp -d)"
# Invoked indirectly via `trap ... EXIT`.
# shellcheck disable=SC2329
cleanup() {
  rm -rf -- "${WORK}"
  return 0
}
trap cleanup EXIT

installed=0
while read -r source version sha256 _; do
  [[ -z "${source}" || "${source}" == \#* ]] && continue
  if [[ ! "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ || ! "${sha256}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "::error::invalid lock entry for ${source}" >&2
    exit 1
  fi
  name="${source##*/}"
  archive="packer-plugin-${name}_${version}_linux_amd64.zip"
  binary="packer-plugin-${name}_v${version}_x5.0_linux_amd64"
  curl -fsSL --proto '=https' --tlsv1.2 -o "${WORK}/${archive}" \
    "${RELEASES}/packer-plugin-${name}/${version}/${archive}"
  if ! printf '%s  %s\n' "${sha256}" "${WORK}/${archive}" | sha256sum --check --status; then
    echo "::error::${archive} does not match its SHA-256 in ${LOCK_NAME}" >&2
    exit 1
  fi
  unzip -p "${WORK}/${archive}" "${binary}" > "${WORK}/${binary}"
  chmod 0755 "${WORK}/${binary}"
  "${PACKER}" plugins install -force -path "${WORK}/${binary}" "${source}"
  installed=$((installed + 1))
done < "${LOCK}"

if [[ "${installed}" -eq 0 ]]; then
  echo "::error::no plugins in ${LOCK_NAME}" >&2
  exit 1
fi
