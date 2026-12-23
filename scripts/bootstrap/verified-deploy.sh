#!/usr/bin/env bash
# Trusted pre-exec launcher for release-gated Shifter deployment subcommands.
# Verifies the complete Git checkout against the signed release manifest revision
# and rejects modified, untracked, or ignored importable files before starting
# the target repository Python entrypoint.
set -euo pipefail

repo_root=""
if [[ $# -ge 2 && "$1" == "--repo" ]]; then
  repo_root="$2"
  shift 2
else
  script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
  repo_root="$(cd -- "${script_dir}/../.." && pwd -P)"
fi

if [[ -n "${BIGRAE_SOURCE_REVISION:-}" ]]; then
  printf 'Refusing caller-supplied BIGRAE_SOURCE_REVISION on checkout launcher\n' >&2
  exit 1
fi
if [[ -n "${PYTHONPATH:-}" ]]; then
  printf 'Refusing caller-supplied PYTHONPATH on checkout launcher\n' >&2
  exit 1
fi

if [[ $# -lt 1 ]]; then
  printf 'Usage: verified-deploy.sh [--repo <checkout>] <subcommand> [args...]\n' >&2
  exit 1
fi

subcommand="$1"
case "${subcommand}" in
  onprem-bootstrap|onprem-database|onprem-keycloak|onprem-messaging|onprem-openbao|onprem-range|onprem-storage)
    manifest_flag="--release"
    is_onprem=1
    ;;
  gcp-deploy|gcp-destroy|gcp-install)
    manifest_flag="--release-manifest"
    is_onprem=0
    ;;
  *)
    printf 'Unsupported release-gated subcommand: %s\n' "${subcommand}" >&2
    exit 1
    ;;
esac

manifest_arg=""
allow_unreleased=0
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  token="${args[$i]}"
  if [[ "${token}" == "--allow-unreleased-tooling" && "${subcommand}" == "gcp-deploy" ]]; then
    allow_unreleased=1
  elif [[ "${token}" == "${manifest_flag}" && $((i + 1)) -lt ${#args[@]} ]]; then
    manifest_arg="${args[$((i + 1))]}"
  elif [[ "${token}" == "${manifest_flag}="* ]]; then
    manifest_arg="${token#*=}"
  fi
done

if [[ -z "${manifest_arg}" ]]; then
  printf 'Missing required %s argument for pre-exec source verification\n' "${manifest_flag}" >&2
  exit 1
fi

if [[ "${is_onprem}" -eq 1 ]]; then
  manifest_file="${manifest_arg%/}/onprem-release.json"
else
  manifest_file="${manifest_arg}"
fi

if [[ ! -f "${manifest_file}" || -L "${manifest_file}" ]]; then
  printf 'Release manifest does not exist as a regular file\n' >&2
  exit 1
fi

if [[ ! -e "${repo_root}/.git" ]]; then
  printf 'Checkout launcher requires a Git repository at %s\n' "${repo_root}" >&2
  exit 1
fi

python_bin="${BIGRAE_PYTHON:-python3}"

expected_revision="$(
  "${python_bin}" -I -c '
import json, re, sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
rev = data.get("source_revision", "") if isinstance(data, dict) else ""
if not isinstance(rev, str) or re.fullmatch(r"[0-9a-f]{40}", rev) is None:
    raise SystemExit(1)
print(rev)
' "${manifest_file}"
)" || {
  printf 'Release manifest does not contain a valid 40-character source_revision\n' >&2
  exit 1
}

head_revision="$(git -C "${repo_root}" rev-parse --verify HEAD)"
if [[ "${allow_unreleased}" -eq 0 && "${head_revision}" != "${expected_revision}" ]]; then
  printf 'Checkout HEAD does not match the release manifest source_revision\n' >&2
  exit 1
fi

status_out="$(git -C "${repo_root}" status --porcelain --untracked-files=all)"
if [[ -n "${status_out}" ]]; then
  printf 'Checkout has local modifications or untracked files; refusing execution\n' >&2
  exit 1
fi

ignored_out="$(git -C "${repo_root}" ls-files --others -i --exclude-standard -- scripts platform shifter)"
if [[ -n "${ignored_out}" ]]; then
  "${python_bin}" -I -c '
import sys
from pathlib import Path
cache_dirs = {".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis"}
unsafe = (".py", ".pth", ".so", ".dll", ".dylib", ".tf", ".tfvars", ".yaml", ".yml", ".json", ".sh", ".j2", ".tpl")
for raw in sys.stdin.read().splitlines():
    entry = raw.strip()
    if not entry:
        continue
    parts = Path(entry).parts
    if any(part in cache_dirs for part in parts):
        continue
    if entry.endswith(".pyc") and "__pycache__" not in parts:
        raise SystemExit(1)
    if entry.endswith(unsafe):
        raise SystemExit(1)
' <<<"${ignored_out}" || {
    printf 'Checkout contains ignored importable or template files; refusing execution\n' >&2
    exit 1
  }
fi

unset BIGRAE_SOURCE_REVISION PYTHONPATH PYTHONSTARTUP PYTHONINSPECT
export PYTHONSAFEPATH=1
export PYTHONDONTWRITEBYTECODE=1
exec "${python_bin}" -P -B "${repo_root}/scripts/bootstrap/deploy.py" "$@"
