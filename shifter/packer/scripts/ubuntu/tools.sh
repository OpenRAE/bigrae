#!/bin/bash
# Development tools for Ubuntu victim AMI
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

echo "=== Installing build-essential ==="
apt-get install -y build-essential

echo "=== Installing Python 3 with pip and venv ==="
apt-get install -y python3 python3-pip python3-venv

echo "=== Installing Node.js 24.x ==="
# Use the signed NodeSource apt repository. The pinned digest binds its signing
# key (fingerprint 6F71F525282841EEDAF851B42F59B5F99B1BE0B4) to this repository.
apt-get install -y ca-certificates curl gnupg
curl -fsS --proto =https -o /tmp/nodesource-repo.gpg.key https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key
echo "b42e0321dabdc24e892115da705cf061167eac12a317f23d329862d0aa0a271d  /tmp/nodesource-repo.gpg.key" | sha256sum --check --strict
install -d -m 0755 /etc/apt/keyrings
gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg /tmp/nodesource-repo.gpg.key
rm -f /tmp/nodesource-repo.gpg.key
echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_24.x nodistro main" \
  > /etc/apt/sources.list.d/nodesource.list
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
