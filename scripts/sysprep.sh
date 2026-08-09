#!/usr/bin/env bash
# Prepares a fully-configured machine to become the Clonezilla golden image.
#
# Run this as the LAST thing on the golden machine, then POWER OFF (not
# reboot) and boot Clonezilla to take the image. See the warning at the end
# for why the difference matters.
#
# What this is for: a whole-disk clone copies per-machine identity along with
# everything else, and several of those identifiers are supposed to be unique
# per host. The launcher's own identity (the hostname) is handled separately
# and automatically by classpad-hostname.service on every boot — this script
# covers the things systemd, D-Bus, SSH and NetworkManager expect to differ.
#
# What this deliberately does NOT touch: installed packages, /opt/classpad
# itself, and the NetworkManager WiFi profile. Carrying the school WiFi
# credentials forward into every clone is one of the main reasons imaging
# beats a fresh install per machine — wiping it here would throw that away.

set -euo pipefail

export PATH="/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"

# Test seam only — real runs leave this unset. See set-machine-hostname.sh
# for the same convention.
ROOT="${CLASSPAD_TEST_ROOT:-}"

if [ -z "$ROOT" ] && [ "$(id -u)" -ne 0 ]; then
    echo "sysprep.sh must be run as root (sudo)" >&2
    exit 1
fi

echo "== [1/7] Resetting /etc/machine-id =="
# systemd documents this as required to be unique per machine. It seeds the
# D-Bus machine ID, journald's log identity, and DHCP DUID/client-identifier
# generation — a fleet sharing one shows up as intermittent DHCP lease
# collisions, which look like flaky WiFi rather than like a cloning problem.
# Truncated rather than deleted: systemd treats an empty (but present)
# /etc/machine-id as "uninitialised" and generates a fresh one at boot,
# which is also what makes ConditionFirstBoot=yes work for anything that
# wants it later.
: > "$ROOT/etc/machine-id"
# Debian normally symlinks this to /etc/machine-id; only a real file needs
# clearing, and removing the symlink itself would break dbus.
if [ -f "$ROOT/var/lib/dbus/machine-id" ] && [ ! -L "$ROOT/var/lib/dbus/machine-id" ]; then
    rm -f "$ROOT/var/lib/dbus/machine-id"
fi

echo "== [2/7] Removing SSH host keys =="
# Only relevant if openssh-server was installed on the golden machine (it
# isn't part of install.sh's package list, but is an easy thing to add by
# hand while building the image). Cloned host keys mean every machine in the
# fleet presents the same SSH identity, which defeats host-key verification
# entirely. Debian's openssh-server regenerates these at boot when absent.
rm -f "$ROOT"/etc/ssh/ssh_host_*

echo "== [3/7] Removing the systemd random seed =="
# Cloned machines would otherwise all start from the same saved entropy
# seed. systemd doesn't credit it as trusted entropy, so this is a small
# hardening step rather than a critical one — but it costs nothing.
rm -f "$ROOT/var/lib/systemd/random-seed"

echo "== [4/7] Clearing NetworkManager DHCP leases =="
# Stale leases from the golden machine make every clone briefly ask for an
# address that isn't theirs. The connection profiles themselves (including
# the school WiFi credentials) are deliberately left alone.
rm -f "$ROOT"/var/lib/NetworkManager/*.lease "$ROOT"/var/lib/NetworkManager/*.leases

echo "== [5/7] Clearing classpad runtime state =="
# config_cache.json is the golden machine's cached server config; machine_id
# is its recorded identity. Both are regenerated on the clone (the cache on
# the first successful poll, machine_id by classpad-hostname.service), and a
# stale copy of either is confusing to anyone reading it by hand while
# diagnosing a machine.
rm -f "$ROOT/opt/classpad/config_cache.json" \
      "$ROOT/opt/classpad/machine_id" \
      "$ROOT/opt/classpad/background_image.png"

# Children's saved word processor stories, from whatever testing was done on
# the golden machine. These would otherwise be copied onto every machine in
# the school — a privacy problem as much as a tidiness one, given this
# directory holds a child's name and free text (see CLAUDE.md's open
# retention-policy decision).
rm -rf "$ROOT/opt/classpad/documents"

echo "== [6/7] Marking the image as a golden image =="
# Purely diagnostic. Every clone rewrites this at boot from its own serial
# (classpad-hostname.service), so a machine still calling itself
# classpad-golden is a machine where that service didn't run — worth being
# able to spot at a glance rather than having to work out which serial
# belonged to the golden box.
printf 'classpad-golden\n' > "$ROOT/etc/hostname"
if grep -q '^127\.0\.1\.1' "$ROOT/etc/hosts" 2>/dev/null; then
    sed -i "s/^127\.0\.1\.1.*/127.0.1.1\tclasspad-golden/" "$ROOT/etc/hosts"
fi

echo "== [7/7] Vacuuming logs =="
# The golden machine's journal is noise on every clone, and it's the bulk of
# what's compressible-but-pointless in the image.
if [ -z "$ROOT" ] && command -v journalctl >/dev/null 2>&1; then
    journalctl --rotate --quiet || true
    journalctl --vacuum-time=1s --quiet || true
fi
rm -rf "$ROOT"/tmp/classpad_* 2>/dev/null || true

cat <<'EOF'

sysprep.sh: done.

  POWER OFF now — do not reboot.

A reboot regenerates /etc/machine-id and re-derives the hostname from this
machine's own serial, which undoes steps 1 and 6 above and puts the golden
machine's identity straight back into the image you are about to take.

Next: boot Clonezilla Live, and save the whole DISK (device-image →
savedisk), not a partition — a partition-only image has no partition table,
no EFI system partition and no bootloader, so it restores to a machine that
will not boot.
EOF

if [ -n "${CLASSPAD_SYSPREP_POWEROFF:-}" ]; then
    echo "sysprep.sh: CLASSPAD_SYSPREP_POWEROFF is set, powering off now."
    poweroff
fi
