#!/bin/bash
# Issue the per-build WinRM TLS certificate for a Windows Packer build.
#
# Usage: WINRM_TLS_PFX_PASSWORD=<per-build password> winrm-tls.sh <output-dir> <dns-name>...
#
# Packer's WinRM client verifies the server certificate against the system trust
# store and the host name it dials. This script makes a one-build CA that can
# vouch only for the given DNS names, issues one server certificate for them,
# and destroys the CA key. It writes:
#   <output-dir>/winrm.pfx.b64  the server key and certificate (PKCS#12, base64),
#                               encrypted with WINRM_TLS_PFX_PASSWORD; the Packer
#                               variable winrm_tls_pfx carries it to the builder.
#   <output-dir>/trust.pem      the system CA bundle plus the one-build CA; run
#                               Packer with SSL_CERT_FILE set to this file.
#
# GCP builders tunnel WinRM through IAP, so Packer dials "localhost". AWS
# builders connect to the instance public DNS name, for example
# "*.us-east-2.compute.amazonaws.com" ("*.compute-1.amazonaws.com" in us-east-1).
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "usage: WINRM_TLS_PFX_PASSWORD=... $0 <output-dir> <dns-name>..." >&2
  exit 2
fi
: "${WINRM_TLS_PFX_PASSWORD:?WINRM_TLS_PFX_PASSWORD is required}"
OUT="$1"
shift
SYSTEM_CA_BUNDLE="${SYSTEM_CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}"
[[ -s "${SYSTEM_CA_BUNDLE}" ]] || { echo "system CA bundle ${SYSTEM_CA_BUNDLE} not found" >&2; exit 1; }

for name in "$@"; do
  [[ "${name}" =~ ^(\*\.)?[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || { echo "invalid DNS name: ${name}" >&2; exit 2; }
done

umask 077
mkdir -p "${OUT}"
WORK="$(mktemp -d)"
# Invoked indirectly via `trap ... EXIT`.
# shellcheck disable=SC2329
cleanup() {
  rm -rf -- "${WORK}"
  return 0
}
trap cleanup EXIT

san=""
permitted=""
for name in "$@"; do
  san+="${san:+,}DNS:${name}"
  permitted+=",permitted;DNS:${name#\*.}"
done

cat > "${WORK}/ca.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = Shifter Packer WinRM build CA
[ca]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical${permitted},excluded;IP:0.0.0.0/0.0.0.0,excluded;IP:0:0:0:0:0:0:0:0/0:0:0:0:0:0:0:0
[leaf]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = ${san}
authorityKeyIdentifier = keyid
EOF

openssl req -x509 -new -newkey rsa:3072 -nodes -keyout "${WORK}/ca.key" -out "${WORK}/ca.crt" \
  -days 2 -config "${WORK}/ca.cnf" -extensions ca 2>/dev/null
openssl req -new -newkey rsa:3072 -nodes -keyout "${WORK}/leaf.key" -out "${WORK}/leaf.csr" \
  -subj "/CN=$1" 2>/dev/null
openssl x509 -req -in "${WORK}/leaf.csr" -CA "${WORK}/ca.crt" -CAkey "${WORK}/ca.key" -CAcreateserial \
  -days 2 -sha256 -extfile "${WORK}/ca.cnf" -extensions leaf -out "${WORK}/leaf.crt" 2>/dev/null
# The CA key is used once. Nothing else can sign for this build.
rm -f -- "${WORK}/ca.key"

openssl pkcs12 -export -inkey "${WORK}/leaf.key" -in "${WORK}/leaf.crt" -name "packer-winrm" \
  -keypbe AES-256-CBC -certpbe AES-256-CBC -macalg SHA256 \
  -passout env:WINRM_TLS_PFX_PASSWORD -out "${WORK}/winrm.pfx"
base64 -w0 "${WORK}/winrm.pfx" > "${OUT}/winrm.pfx.b64"
cat "${SYSTEM_CA_BUNDLE}" "${WORK}/ca.crt" > "${OUT}/trust.pem"
