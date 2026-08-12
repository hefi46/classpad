#!/usr/bin/env bash
# Run once by plugin-install.sh (as root) on install and on every version
# bump. Deliberately not added to scripts/install.sh's base package list —
# this plugin is excluded from server/seed_plugins.py's default catalogue on
# purpose (see manifest.json's description and CLAUDE.md's Plugin System
# section), so a machine that never has this plugin uploaded to it never
# gets xterm installed either. Idempotent: apt no-ops if xterm is already
# present.
set -euo pipefail

if command -v xterm >/dev/null 2>&1; then
    exit 0
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends xterm
