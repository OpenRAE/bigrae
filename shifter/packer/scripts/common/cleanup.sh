#!/bin/bash
# Pre-AMI cleanup to reduce image size
set -euo pipefail

echo "=== Cleaning up ==="

# Clear apt cache
apt-get clean
apt-get autoremove -y
rm -rf /var/lib/apt/lists/*

# Clear temp files
rm -rf /tmp/*
rm -rf /var/tmp/*

# Clear logs
find /var/log -type f -name "*.log" ! -name "xrdp*.log" -delete
find /var/log -type f -name "*.gz" -delete
journalctl --vacuum-time=1d 2>/dev/null || true

# Clear bash history
rm -f /root/.bash_history
rm -f /home/*/.bash_history
history -c 2>/dev/null || true

# Clear SSH host keys (will be regenerated on first boot)
rm -f /etc/ssh/ssh_host_*

# Sealed images must not clone a running daemon's persisted identity. Preserve
# its image cache, but stop socket activation before removing identity files.
if command -v dockerd >/dev/null 2>&1; then
    systemctl stop docker.service docker.socket
    rm -f /var/lib/docker/engine-id /etc/docker/key.json
fi

# A sealed image must not hold a password that logs in. Each instance gets its
# own password after it boots. A locked ("!") or disabled ("*") field is safe.
# An empty field is not: PAM nullok accepts it.
usable=()
while IFS=: read -r account password _; do
    case "${password}" in
        '!'* | '*'*) ;;
        *) usable+=("${account}") ;;
    esac
done < <(getent shadow)
if ((${#usable[@]})); then
    echo "ERROR: these accounts have a usable password: ${usable[*]}" >&2
    exit 1
fi

echo "=== Cleanup complete ==="
