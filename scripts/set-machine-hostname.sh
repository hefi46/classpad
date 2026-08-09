#!/usr/bin/env bash
# Derives this machine's identity from its own SMBIOS serial number and
# applies it as the hostname (CPad<serial>).
#
# Extracted from install.sh's own hostname step (2026-08-09) so there is one
# implementation, not two that drift — same reasoning as wifi-configure.sh.
# Two callers:
#   - scripts/install.sh, when provisioning a machine directly
#   - classpad-hostname.service, on every boot
#
# The boot-time caller is what makes whole-disk Clonezilla clones
# self-personalise. A restored image carries the golden machine's hostname,
# and the hostname *is* the machine's identity as far as the server is
# concerned (launcher/config.py's get_machine_id() is just
# socket.gethostname()) — so a fleet of clones that all keep the golden name
# collapses into a single row in the admin portal: telemetry from every
# machine overwrites the same row, and a "Return to Home" aimed at one of
# them is delivered to all of them.
#
# Runs on every boot rather than once behind a marker file. A marker is one
# more thing to get out of sync with the golden image (sysprep would have to
# remember to clear it, and a restore of a non-sysprepped image would keep
# the golden machine's marker and never personalise at all). Re-deriving the
# name costs one dmidecode call and writes nothing when it already matches.
#
# Note the consequence: a hostname set by hand is reverted on the next boot.
# That's intended. Per-machine friendly naming is the admin portal's
# display_name field, which lives server-side and never touches the machine
# (see CLAUDE.md's Central Server section).
#
# Deliberately never fatal — a machine whose firmware reports no usable
# serial should still boot to a working kiosk under whatever name it has,
# not fail to start. Same "WiFi is best-effort at install time" posture as
# wifi-configure.sh.
#
# Assumes it is already running as root: install.sh checks that at its top,
# and the systemd unit runs as root. No separate check here, so the test
# suite can exercise it unprivileged against CLASSPAD_TEST_ROOT below.

set -euo pipefail

export PATH="/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"

# Test seam only — every real caller leaves this unset and operates on the
# real filesystem. Lets the test suite point the whole script at a synthetic
# tree instead of needing root and a real /etc.
ROOT="${CLASSPAD_TEST_ROOT:-}"
ETC_HOSTNAME="$ROOT/etc/hostname"
ETC_HOSTS="$ROOT/etc/hosts"
DEPLOY_DIR="$ROOT/opt/classpad"
KIOSK_USER="classpad"

SERIAL="$(dmidecode -s system-serial-number 2>/dev/null | tr -d '[:space:]' || true)"
if [ -z "$SERIAL" ] || [ "$SERIAL" = "None" ]; then
    echo "set-machine-hostname.sh: WARNING dmidecode returned no usable serial number; leaving hostname untouched" >&2
    exit 0
fi

MACHINE_ID="CPad$SERIAL"

# Persistent name. hostnamectl would do this and the transient name in one
# call, but it needs systemd-hostnamed over D-Bus — not something to depend
# on this early in boot (this unit is ordered before network-pre.target), and
# it fails outright in a chroot. Writing the file and calling the hostname
# syscall directly is equivalent and has neither dependency.
if [ ! -f "$ETC_HOSTNAME" ] || [ "$(cat "$ETC_HOSTNAME")" != "$MACHINE_ID" ]; then
    printf '%s\n' "$MACHINE_ID" > "$ETC_HOSTNAME"
    echo "set-machine-hostname.sh: hostname set to $MACHINE_ID"
fi

# Transient (live) name, so this takes effect without a reboot. Skipped when
# running against a test root, where changing the real host's name would be
# an unpleasant surprise.
if [ -z "$ROOT" ] && [ "$(hostname)" != "$MACHINE_ID" ]; then
    hostname "$MACHINE_ID"
fi

# /etc/hosts' 127.0.1.1 line, left pointing at the old name otherwise —
# found on real hardware: harmless in itself, but every subsequent `sudo`
# invocation prints "unable to resolve host <old-name>" until it's fixed.
if [ -f "$ETC_HOSTS" ]; then
    if grep -q '^127\.0\.1\.1' "$ETC_HOSTS"; then
        if ! grep -qP "^127\.0\.1\.1\s+\Q$MACHINE_ID\E\$" "$ETC_HOSTS"; then
            sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$MACHINE_ID/" "$ETC_HOSTS"
        fi
    else
        printf '127.0.1.1\t%s\n' "$MACHINE_ID" >> "$ETC_HOSTS"
    fi
fi

# Written as a record rather than something the launcher reads — it resolves
# its own identity with socket.gethostname(). Kept in step with the hostname
# so anyone reading it by hand isn't misled (see pre-build-decisions.md §7).
if [ -d "$DEPLOY_DIR" ]; then
    if [ ! -f "$DEPLOY_DIR/machine_id" ] || [ "$(cat "$DEPLOY_DIR/machine_id")" != "$MACHINE_ID" ]; then
        echo "$MACHINE_ID" > "$DEPLOY_DIR/machine_id"
    fi
    if id -u "$KIOSK_USER" >/dev/null 2>&1; then
        chown "$KIOSK_USER":"$KIOSK_USER" "$DEPLOY_DIR/machine_id"
    fi
fi
