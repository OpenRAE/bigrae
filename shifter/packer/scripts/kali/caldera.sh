#!/bin/bash
# Install MITRE Caldera adversary emulation platform
# https://github.com/mitre/caldera
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

echo "=== Installing Caldera dependencies ==="
apt-get install -y zlib1g zlib1g-dev golang

# shellcheck source=SCRIPTDIR/../common/verified-fetch.sh
source /tmp/shifter-verified-fetch.sh

echo "=== Cloning Caldera with all submodules (includes emu plugin) ==="
# The commit pins Caldera and, through its gitlinks, every submodule.
# caldera-requirements.lock is compiled from this commit's requirements.txt.
CALDERA_COMMIT="628cffe249d4ef04b6ce0f4ebed2ab3bad8f6e3c"
git clone https://github.com/mitre/caldera.git /opt/caldera
git -C /opt/caldera checkout --detach "${CALDERA_COMMIT}"
if [[ "$(git -C /opt/caldera rev-parse HEAD)" != "${CALDERA_COMMIT}" ]]; then
  echo "FATAL: Caldera is not at ${CALDERA_COMMIT}" >&2
  exit 1
fi
git -C /opt/caldera submodule update --init --recursive

echo "=== Installing uv to manage a Caldera-supported Python ==="
# Kali Rolling now ships Python 3.14, but Caldera's pinned requirements
# (pyyaml==6.0.1, aiohttp-apispec==3.0.0b2, ...) predate it — several have no
# cp314 wheels and are not 3.14-compatible. Run Caldera under a supported
# Python 3.12 via a uv-managed standalone interpreter, so the bake does not
# depend on whichever python3.x Kali's repos currently package.
# The uv archive is pinned by SHA-256 (its GitHub build attestation is verified).
# uv checks the Python download against the SHA-256 that this uv release holds.
UV_VERSION="0.13.15"
UV_SHA256="0bfe1e1319fcf977189b2cae1e39de6525f9412714a580b5c6d209d03e7dceab"
CALDERA_PYTHON="3.12.16"
fetch_verified \
  "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-x86_64-unknown-linux-gnu.tar.gz" \
  "${UV_SHA256}" /tmp/uv.tar.gz
tar -xzf /tmp/uv.tar.gz -C /usr/local/bin --strip-components=1 \
  uv-x86_64-unknown-linux-gnu/uv uv-x86_64-unknown-linux-gnu/uvx
rm -f /tmp/uv.tar.gz
export UV_PYTHON_INSTALL_DIR=/opt/uv/python
export PATH="/usr/local/bin:${PATH}"
uv python install "${CALDERA_PYTHON}"

echo "=== Creating Python 3.12 venv and installing requirements ==="
cd /opt/caldera
uv venv --python "${CALDERA_PYTHON}" .venv
# Keep the uv-managed interpreter world-readable so a non-root range user can run
# Caldera from the baked image (the venv symlinks into UV_PYTHON_INSTALL_DIR).
chmod -R a+rX /opt/uv/python
# The virtual environment exists only on the build guest.
# shellcheck source=/dev/null
source .venv/bin/activate
# Every package and build dependency must match a SHA-256 in the locks.
# aiohttp-apispec==3.0.0b2 is the one sdist-only dependency with no PyPI wheel
# (pure Python). Keep wheels-only for everything else so setup scripts are not
# executed for the rest of the tree (SonarCloud shell:S8541).
uv pip install --require-hashes --require-build-hashes \
  --only-binary :all: --no-binary aiohttp-apispec \
  --build-constraints /tmp/caldera-build-requirements.lock \
  -r /tmp/caldera-requirements.lock

echo "=== Starting server with --build to compile VueJS UI and download content ==="
# Start server in background, let it initialize and build UI
timeout 180 python3 server.py --insecure --build || true
# Give it time to initialize
sleep 60
pkill -f "python3 server.py" || true

deactivate

echo "=== Creating convenience start script ==="
cat > /usr/local/bin/start-caldera << 'SCRIPT'
#!/bin/bash
cd /opt/caldera
source .venv/bin/activate
python3 server.py --insecure "$@"
SCRIPT
chmod +x /usr/local/bin/start-caldera

echo "=== Caldera installation complete ==="
echo "Start with: start-caldera"
echo "Access at: http://localhost:8888 (red/admin)"
