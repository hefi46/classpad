# Hardware Notes & Bug Investigations

This document captures detailed bug investigations, fixes, and hardware-specific findings discovered during development on real Lenovo ThinkPad 11e hardware.

---

## Persistent Bar

### Hardware volume keys non-functional (2026-07-31)
**Investigated:** Hardware volume keys as a bar-independent volume path (relevant since volume is unreachable while the bar is covered by fullscreen apps).

**Finding:** Keys don't generate any input event on this hardware at the kernel level, despite `thinkpad_acpi` advertising `KEY_VOLUMEUP`/`KEY_VOLUMEDOWN` as capabilities.

**Verification:** Re-checked with `evtest` against `/dev/input/event8` ("ThinkPad Extra Buttons") across two separate real-time capture windows while physically pressing the volume keys: zero `EV_KEY` events of any kind. The capability is advertised but genuinely never fires from this firmware/kernel combination.

**Decision:** Not pursued further. The on-screen slider is the only volume control, and it's unavailable during fullscreen apps.

---

## Pygame Launcher

### Poll scheduling anchored to boot time (2026-08-09)
**Bug:** `run_poller`'s `last_poll`/`last_telemetry` were compared against `time.monotonic()`, whose origin is **boot**. Seeding them with `0.0` didn't mean "long ago", it meant "at boot" — every interval check was asking whether *uptime* had passed the interval rather than whether the interval had elapsed since the poller started.

**Symptoms:**
- First `/config` poll waited until uptime hit 30s
- First telemetry POST until uptime hit 300s (freshly booted machine took five minutes to appear on the admin portal)
- Info panel's "Refresh config now" button was silent no-op for first 30s of uptime

**Fix:** Both are now `None` ("never done yet", always fires immediately) and refresh request is an explicit `force_poll` flag rather than a sentinel value smuggled through `last_poll`.

**Found by:** Test suite failing on a short-uptime host. Regression tests: `tests/test_config.py::test_run_poller_polls_immediately_at_startup`, `::test_run_poller_refresh_request_forces_an_immediate_poll`.

---

## Plugin System

### Plugin permissions bug (2026-07-31)
**Bug:** `plugin-install.sh` creates its extraction staging dir via `mktemp -d` (mode `0700`), then does `cp -a "$PLUGIN_ROOT/." "$TARGET_DIR/"` — `cp -a`'s attribute preservation propagates that `0700` onto `$TARGET_DIR` itself, leaving the installed plugin unreadable by anyone but root.

**Context:** Pre-existing bug in the script (Phase 3), but only surfaced when installer (root, via plugin-deploy timer) and reader (`classpad`) became different users. Previously same-user invocations masked the issue.

**Symptoms:** Freshly-installed plugin invisible to `plugin_manager.scan_plugins()` and unreadable by the launcher.

**Fix:** `chmod -R a+rX "$TARGET_DIR"` after the copy — read+execute only, not write, since installed plugin content is read-only once deployed.

**Confirmed:** Isolated with `bash -x` and `stat` before/after on exact line.

---

### Corrupt icon crash-loop (2026-08-03)
**Bug:** An orphaned local plugin copy with a corrupt `icon.png` (magic bytes only, not a real decodable image) crash-looped `classpad-launcher.service` indefinitely.

**Details:** `Button._load_icon()` (`launcher/button.py`) called `pygame.image.load()` deep inside `main()`'s startup path. Uncaught `pygame.error: Unsupported image format` took the whole process down before the first frame ever painted. `systemd`'s `Restart=always` just relaunched into the identical crash every ~3-4 seconds.

**Why recovery didn't help:** This is a genuine unhandled exception, not a hang. The recovery hotkey only kills/restarts processes, and restarting reproduces the exact same crash.

**Fix:** `plugin_manager.validate_manifest()` now attempts `pygame.image.load()` on the icon and raises `PluginValidationError` if it can't be decoded. `scan_plugins()`'s existing try/except skip-with-a-warning handling (already used for missing `manifest.json`) catches this too — one plugin with a broken icon is skipped and logged instead of taking the whole launcher down.

**Verified:** `pygame.image.load()` safe to call with no `pygame.init()`/display mode set (needed since `plugin_manager.py` is also imported headlessly by `scripts/plugin_deploy.py`).

**Regression tests:** `tests/test_plugin_manager.py::test_corrupt_icon_file_rejected` and `test_scan_plugins_skips_corrupt_icon_without_crashing`.

---

## App Launching

### Launch-on-press pointer freeze (2026-07-31)
**Bug:** Launching on `pygame.MOUSEBUTTONDOWN` (press) let the child window take over the screen while a real physical click was still mid-press. This desyncs Openbox's synchronous click-to-focus grab (`XGrabButton`, `GrabModeSync` expects press and release to resolve against the same window) and freezes all pointer input system-wide.

**Symptoms:** Clicks and hover dead everywhere — launcher, bar, launched app — while keyboard kept working and nothing crashed.

**Why tests missed it:** Synthetic clicks (`xdotool`) send press+release near-instantaneously and never hit this timing window. Phase 5 click-cycle gate passed despite the bug existing.

**Fix:** `launcher/main.py` launches on `pygame.MOUSEBUTTONUP` (release), not `MOUSEBUTTONDOWN`.

**See:** TODO.md Phase 5 for full diagnosis.

---

### Chromium F11 fullscreen-escape
**Bug:** A child pressing F11 inside `--app` mode escaped to real `_NET_WM_STATE_FULLSCREEN` and hid the bar.

**Subtlety:** Visually subtle since `--app` already hides address bar/tabs, so nothing else looked different.

**Fix:** Chromium managed policy `FullscreenAllowed: false` in `system/chromium/policies/managed/classpad-policy.json`.

**Verified:** F11 is now a no-op (state stays `MAXIMIZED_VERT`/`MAXIMIZED_HORZ`, bar stays visible).

---

## Staff Recovery

### Home button restarting bar (2026-08-02)
**Bug:** Before the `--full` split, Home reused the same script the hotkey used, so every routine Home click also SIGKILLed and visibly restarted the bar.

**Fix:** `recovery.sh` split into two modes:
- **Default (no args):** kills child processes only (Home button path)
- **`--full`:** also force-kills bar and launcher themselves (emergency hotkey only)

**When:** Split was needed the moment bar/launcher force-kill was added, not just for emergency path.

---

## Install Script Issues

### systemctl under d-i chroot (preseed path)
**Bug:** `systemctl enable --now` / `daemon-reload` try to talk to a live systemd over D-Bus and fail outright in a chroot. Under `set -euo pipefail`, this aborted the whole script at step 4 of 15.

**Fix:** `enable_and_start_if_live()` — always does symlink-only `enable` (safe anywhere) but only does `start`/`daemon-reload` when `/run/systemd/system` exists (real running systemd, per systemd.exec(5)).

**Status:** Still correct and still needed.

---

### Stale deb cdrom: apt source (2026-08-09)
**Bug:** `install.sh` ran from `late_command` at d-i's `07preseed` hook, before d-i's own `finish-install.d/10apt-cdrom-setup` cleanup, so `/etc/apt/sources.list` still carried the installer's CD-ROM entry. `apt-get update` treats any one failed source as fatal and exited 100, aborting step 1 of 15.

**Fix:** Strip `^deb cdrom:` immediately before that `apt-get update` — harmless no-op on a normally-booted machine.

---

## Development Environment (Client)

### ALSA underruns (2026-07-31)
**Symptom:** systemd journal showed `ALSA lib pcm.c:(snd_pcm_recover) underrun occurred` from `launcher.main` recurring every 1-7 minutes, unrelated to actual button clicks. Happened while idle, not just when `click.wav` plays — SDL keeps the mixer's ALSA stream open for the whole process lifetime.

**Investigation:** `click.wav` is 44100Hz, pygame's mixer defaults to 44100Hz, but this hardware's HDA Intel PCH codec only runs natively at 48000Hz, so ALSA was continuously resampling.

**Partial fix:** Added `pygame.mixer.pre_init(frequency=48000, size=-16, channels=2, buffer=4096)` in `launcher/main.py` before `pygame.init()` to request the native rate directly and give a larger buffer.

**Result:** Did not fully fix it. Verified on real hardware: one underrun still recurred ~4.5 minutes after restart (vs. every 1-7 min before). The launcher's own render loop runs at ~54-63% CPU on this Celeron N, and periodic scheduling contention for the audio thread is a more likely root cause than sample-rate mismatch alone.

**Impact:** `snd_pcm_recover` self-heals the stream automatically each time. Has not been observed to cause an audible glitch (just a defensive-recovery log line).

**Status:** Treat as a known, low-severity open item, not a fixed bug. If it needs to go away entirely, next step would be profiling whether the render loop itself can be cheaper (or given real-time scheduling priority for the audio thread) rather than further mixer tuning.

---

### Chromium website plugins failing silently (2026-07-31)
**Bug:** `install -d -o classpad -g classpad ".../.config/openbox"` (Phase 11) only chowns the *leaf* directory it's given, not any parent directories it has to create along the way — `.config` itself was left owned by `root`.

**Symptoms:** Chromium couldn't create `~/.config/chromium/Crash Reports` for its crash database, treated that as fatal. Every website-type launch crashed within ~1 second with `chrome_crashpad_handler: --database is required` followed by SIGTRAP, before any window appeared.

**Reproduced with:** Completely bare `chromium about:blank` — nothing to do with this project's own Chromium flags.

**Ruled out extensively:** Package corruption (reinstalled — no change), Debian security-update regression (downgraded — same crash), Chromium managed policy file, unrelated `tailscale` install, AppArmor (no denials logged), sandbox flags, `--single-process`, `--no-zygote`, disk/`/dev/shm`/ulimits, `XDG_RUNTIME_DIR`.

**Fix:** Chown `.config` itself explicitly in `install.sh` (Phase 11) before creating the `openbox` subdirectory inside it, regardless of whether `.config` already existed going in.

**Verified:** Full Chromium process tree (browser, crashpad with correct `--database=` flag, zygotes, GPU process, renderers) now starts and stays up. Real website plugin (Bluey/ABC iview) renders its actual page inside the bar-and-launcher chrome.

---

### Ctrl+Alt+F1-F12 VT switching (2026-07-31)
**Bug:** A real physical Ctrl+Alt+F2 press dropped straight to a text-mode console with no easy way back for a non-technical teacher.

**Confirmed:** The classpad session (Xorg, bar, launcher) was still alive on its own VT the whole time, just not the active/displayed one. `chvt` back to it recovered everything with no other damage.

**Root cause:** LightDM's Xorg already runs with `-novtswitch`, but that flag only controls whether the server force-switches VTs on its own startup/exit, not the live Ctrl+Alt+Fn hotkey during a running session.

**Fix:** `Option "DontVTSwitch" "true"` in `system/X11/xorg.conf.d/10-classpad-no-vtswitch.conf` (new in Phase 11's `install.sh`, step 5/12).

**Verified:** Both via `xdotool` and confirmed the active VT (`/sys/class/tty/tty0/active`) never changes across `Ctrl+Alt+F1`/`F2`/`F3`/`F7` after a LightDM restart picks up the config.

---

### Audio boots muted
**Finding:** `Master` and `Capture` are muted and at 0% out of the box on this hardware.

**Confirmed via:** `platform::mute`/`platform::micmute` LEDs, which mirror the real ALSA switch state via the kernel's `snd_ctl_led` module — not a separate/stuck indicator.

**Details:** `Speaker`/`Headphone`/`PCM` are already unmuted at 100%, so `Master` is the only gate that matters.

**Fix:** `scripts/install.sh` (Phase 11) unmutes and sets a sane default: `amixer sset Master 70% unmute` (matching the bar's default slider position). Without this, a freshly imaged machine will be silent with no visible error.

---

### Missing packages
**Found during install.sh runs:**

1. **`alsa-utils`** (provides `amixer`, used by the bar's volume slider): ALSA kernel stack was present and correctly loaded, but with no `amixer` binary installed, every volume-slider drag silently failed (`Popen` on a nonexistent binary). No visible symptom beyond "the slider doesn't seem to do anything."

2. **`python3-xlib`** (imported as `Xlib` by `bar/bar.py` for the strut hints): Silent/absent until something tries to use it.

3. **`rsync`** (used by `scripts/install.sh` to deploy the repo to `/opt/classpad`): Not present on this image by default.

All now in Required Packages list.

---

## Server Issues

### pygame missing from server requirements (2026-08-05)
**Bug:** First `quickstart.sh` run on test box: container booted and bound port 5000, but every gunicorn worker crashed and restart-looped on `ModuleNotFoundError: No module named 'pygame'`.

**Root cause:** `server/routes/admin.py` imports `launcher.plugin_manager` to reuse manifest-validation schema. `plugin_manager.py` has imported `pygame` at module level since the 2026-08-03 corrupt-icon fix, but `server/requirements.txt` was never updated to list it — it only had `Flask`/`gunicorn`.

**Fix:** Added `pygame` to `server/requirements.txt`. Also corrected stale `server/Dockerfile` comment that claimed `plugin_manager.py` had "no pygame import at module level" (stopped being true 2026-08-03).

**Note:** Manylinux pygame wheels bundle SDL2, so module-level `import pygame` alone shouldn't need extra `apt`/system packages (server never calls `pygame.init()` or sets a display mode). Not yet re-verified with real `docker compose up --build` on real hardware since the fix.

---

### Dockerfile CMD broke under sh (2026-08-05)
**Bug:** Switching the Dockerfile's `CMD` to shell form (`sh -c "... && exec gunicorn ..."`, needed to run the seed script first) broke: `sh` in the `python:3.12-slim` image is `dash`, not `bash`, and dash parses the bare `()` in `server.app:create_app()` as a subshell.

**Symptoms:** `sh: 1: Syntax error: "(" unexpected`, container failing to start at all.

**Fix:** Single-quote the factory string in the `CMD` array.

**Found on:** Real deployed server immediately after previous fix.

---

## Provisioning / Imaging

### install.sh automatic reboot (2026-08-07)
**Rationale:** Several earlier steps only take effect on a fresh boot (hostname change, GRUB/VT-switch config, LightDM autologin drop-in). Leaving that to whoever ran the script (often non-technical) risked a machine left half-applied indefinitely.

**Implementation:** Final step (`[15/15]`). `CLASSPAD_SKIP_REBOOT` (any non-empty value) opts out, for test suite or manual inspection.

---

### graphical.target not set by default (2026-08-07)
**Finding:** A minimal, no-desktop-task base OS install leaves the system's default systemd target at `multi-user.target`. Installing the `lightdm` *package* alone only wires `lightdm.service` into `graphical.target`'s dependency tree, which is never reached unless something is actually booting to `graphical.target`.

**Fix:** `install.sh` runs `systemctl set-default graphical.target` as part of the autologin step. Cheap, offline (symlink-only), idempotent — safe to run unconditionally regardless of how underlying OS was installed.

---

### Binaries vs seeded catalogue (2026-08-05)
**Found while building:** Only `libreoffice-writer` was installed on dev/test hardware, so Calc/Impress showed greyed out in LibreOffice Start Center despite having valid, catalogued plugin tiles.

**Root cause:** Seeding only delivers the plugin *bundle* (manifest+icon zip) to `plugins_dir()`/`plugin_deploy.py` — it says nothing about whether the underlying program is actually installed.

**Fix:** Added all curated apps' packages to `scripts/install.sh`'s apt dependency list (step 1/13). See "Required packages" in CLAUDE.md. A freshly imaged machine now has every binary the seeded catalogue's tiles need, whether or not that tile is enabled yet.

---

## Server Host Bring-up (2026-08-03)

Bare Debian 13 trixie test box findings (standing in for eventual Ubuntu Server/Hyper-V target):

- **Docker already present:** `docker` + the `docker compose` plugin were already present (Debian trixie ships them). Don't assume this holds on every future host; verify with `docker compose version` first.

- **Docker group:** Invoking user not in `docker` group by default. Plain `docker`/`docker compose` commands get "permission denied" on socket. Either run compose via `sudo`, or `sudo usermod -aG docker <user>` and re-login.

- **Missing .env:** `server/docker-compose.yml` requires `CLASSPAD_ADMIN_USERNAME`, `CLASSPAD_ADMIN_PASSWORD`, `CLASSPAD_SECRET_KEY` with no defaults. No template/example env file in repo, so fresh checkout needs `server/.env` (gitignored) hand-created before first `up`.

- **Firewall:** This box's firewall (`iptables` INPUT policy `ACCEPT`, no `ufw`) let port 5000 through with no extra rule. A hardened target (real Ubuntu Server deployment, or any box with `ufw` enabled) will need explicit allow rule for 5000/tcp.

- **End-to-end verified:** Against real client on same LAN: `GET /config/<machine_id>`, `GET /plugins/`, and client's `DEFAULT_SERVER_URL` port (5000) all lined up with no changes needed.
