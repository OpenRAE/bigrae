#!/bin/bash
# Download helpers for the Linux bakes. A build script sources this file after
# Packer uploads it to /tmp/shifter-verified-fetch.sh.
#
# fetch_verified <url> <sha256> <out>
#   Download <url> to <out> over HTTPS. Keep the file only when its SHA-256
#   is <sha256>.
#
# install_apt_key <url> <keyring> <fingerprint>...
#   Download an OpenPGP key file over HTTPS. Write to <keyring> only the
#   primary keys with the given fingerprints. Each fingerprint must be in the
#   download.

fetch_verified() {
  local url="$1" sha256="$2" out="$3"
  curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 -o "${out}" "${url}"
  if ! printf '%s  %s\n' "${sha256}" "${out}" | sha256sum --check --status; then
    rm -f "${out}"
    echo "FATAL: ${url} does not match SHA-256 ${sha256}" >&2
    return 1
  fi
}

install_apt_key() {
  local url="$1" keyring="$2"
  shift 2
  if (($# == 0)); then
    echo "FATAL: install_apt_key needs at least one fingerprint for ${url}" >&2
    return 1
  fi
  local work status=0
  work="$(mktemp -d)"
  _install_apt_key_in "${work}" "${url}" "${keyring}" "$@" || status=$?
  gpgconf --homedir "${work}" --kill all 2>/dev/null || true
  rm -rf "${work}"
  return "${status}"
}

_install_apt_key_in() {
  local work="$1" url="$2" keyring="$3"
  shift 3
  curl -fsS --proto '=https' --tlsv1.2 -o "${work}/download" "${url}"
  gpg --homedir "${work}" --batch --quiet --import "${work}/download" 2>/dev/null || true
  local primary fingerprint
  primary="$(gpg --homedir "${work}" --batch --with-colons --list-keys 2>/dev/null \
    | awk -F: '$1 == "pub" { want = 1; next } $1 == "fpr" && want { print $10; want = 0 }')"
  for fingerprint in "$@"; do
    if ! grep -qx "${fingerprint}" <<< "${primary}"; then
      echo "FATAL: ${url} does not hold the key ${fingerprint}" >&2
      return 1
    fi
  done
  gpg --homedir "${work}" --batch --export "$@" > "${work}/keyring"
  install -m 0644 "${work}/keyring" "${keyring}"
}
