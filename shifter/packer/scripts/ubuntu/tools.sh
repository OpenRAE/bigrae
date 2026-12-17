#!/bin/bash
# Development tools for Ubuntu victim AMI
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

echo "=== Installing build-essential ==="
apt-get install -y build-essential

echo "=== Installing Python 3 with pip and venv ==="
apt-get install -y python3 python3-pip python3-venv

echo "=== Installing Node.js 24.x ==="
# NodeSource apt repository for Node.js 24.x. apt trusts only the NodeSource
# signing key pinned here, and prefers NodeSource's nodejs to Ubuntu's.
apt-get install -y ca-certificates curl gnupg
# shellcheck source=SCRIPTDIR/../common/verified-fetch.sh
source /tmp/shifter-verified-fetch.sh
install_apt_key https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
  /usr/share/keyrings/nodesource.gpg \
  6F71F525282841EEDAF851B42F59B5F99B1BE0B4
cat > /etc/apt/sources.list.d/nodesource.sources << EOF
Types: deb
URIs: https://deb.nodesource.com/node_24.x
Suites: nodistro
Components: main
Architectures: $(dpkg --print-architecture)
Signed-By: /usr/share/keyrings/nodesource.gpg
EOF
cat > /etc/apt/preferences.d/nodejs << 'EOF'
Package: nodejs
Pin: origin deb.nodesource.com
Pin-Priority: 600
EOF
apt-get update
apt-get install -y nodejs

echo "=== Installing additional tools ==="
apt-get install -y \
  git \
  curl \
  nano \
  netcat-openbsd \
  tmux

# Configure tmux for mouse scrolling (enables xterm.js scrollbar in web terminal)
cat > /etc/tmux.conf << 'EOF'
set -g mouse on
EOF

echo "=== Tools setup complete ==="
