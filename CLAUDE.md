# Classpad — Claude Code Project Context

## What This Is

Classpad is a lightweight Linux kiosk launcher designed for 5-6 year old children in a primary school classroom. It runs on older Lenovo ThinkPad 11e hardware (3rd/5th gen, Celeron N-series, 4GB RAM) running Debian 13 (Trixie) with Openbox on X11.

Children auto-login to a fullscreen launcher with large colourful buttons. Each button launches an educational app, a website in kiosk mode, or a custom mini-app. There is no desktop, no file manager, no taskbar — just the launcher and a persistent bar.

A central server (Docker, local network) manages app configuration and deployment. Teachers access a web admin portal to update which apps appear on which machines.

**Additional Documentation:**
- **HARDWARE-NOTES.md** — detailed bug investigations, hardware-specific findings, and fixes discovered during development on real 11e hardware
- **DESIGN-TOKENS.md** — complete visual design specification including palette, typography, animations, and UI patterns

---

## Architecture

### Persistent Bar
- Built with **PyGTK** (python3-gi / GObject Introspection)
- Runs as a separate process, started before the launcher
- **Runs as a systemd `--user` unit (`classpad-bar.service`), `Restart=always`, added 2026-08-02** — previously just backgrounded (`bar.py &`) from `system/openbox/autostart` with nothing to bring it back if it crashed or wedged. Started from autostart via `systemctl --user start`, same as the launcher and for the same reason (see Pygame Launcher below): enabling it on `default.target` directly would let it race X coming up and crash-loop. Being a proper unit is what lets the recovery hotkey target it (see Staff Recovery below).
- Uses EWMH strut hints (`_NET_WM_STRUT_PARTIAL`) to reserve screen space at the top, and `_NET_WM_STATE_ABOVE` to stay on top
- Height: 55px at top of screen
- Contains: Home button, current activity label, volume control, clock
- Volume control is not optional — classroom audio complaints are the most common real-world support request for this kind of deployment. No "Call Teacher" button — cut from scope; the teacher is physically present in the classroom.
- Clicking Home kills all child processes and signals the launcher to return to the home screen
- All other apps (Pygame launcher, Chromium, TuxPaint etc.) run in the remaining screen area below the bar
- **Verified on real 11e hardware (2026-07-30):** struts/above-state reliably keep the bar visible over the launcher and any non-fullscreen window (`_NET_WORKAREA` correctly reserves the top 55px). They do **not** survive a genuinely fullscreen child — GCompris-qt and TuxMath both set `_NET_WM_STATE_FULLSCREEN` and Openbox stacks them above the bar, covering it entirely. This is a known, accepted limitation, not a bug to fix: see "Recovery model" below for why it's still safe.
- Hardware volume keys don't generate input events on this hardware (despite `thinkpad_acpi` advertising the capabilities). The on-screen slider is the only volume control. See HARDWARE-NOTES.md for investigation details.

### Pygame Launcher (home screen)
- **Pygame** fullscreen window occupying the non-bar area
- Reads installed plugins from `/opt/classpad/plugins/` and renders a button grid
- Buttons have: large icon, label, and a type (`app`, `website`, or `custom`)
- **Paginated grid, not shrink-to-fit (redesigned 2026-08-02).** `launcher/config.py`'s `compute_page_grid()` derives a fixed `(cols, rows, tile_size)` from the screen area alone (capped at `MAX_TILE_SIZE`, floored at `button.ICON_SIZE`) — tile size is constant on every page regardless of plugin count, so installing more plugins adds pages instead of shrinking every tile on the home screen. `launcher/pager.py`'s `Pager` renders left/right arrow buttons (disabled/greyed at the first/last page) and numbered "1 2 3" page indicators, iPad-home-screen style. `main.py` keeps the full plugin list around and rebuilds the current page's buttons on pager clicks and on poller-driven config updates (which also clamps the current page if the new list is shorter, so it can't end up pointing at a page that no longer exists).
- On button click: launches the target as a subprocess, then waits for it to exit
- Polls the central server for config updates on a configurable interval
- Falls back to locally cached config if server is unreachable
- Runs as a systemd service with `Restart=always`
- **Server polling (Phase 9), implemented 2026-07-31.** `launcher/config.py`'s `run_poller()` runs on its own daemon thread, started by `main.py` — required because the main thread blocks synchronously in `process_manager.wait_for_exit()` for however long a child app is open (potentially the whole school day), so polling/telemetry can't live in the render loop. The poller never touches pygame or constructs `Button` objects (SDL surface work is main-thread-only); it hands the main thread already-locally-installed `Plugin` objects via a `queue.Queue(maxsize=1)`, which the render loop drains non-blockingly each frame. Server base URL: `CLASSPAD_SERVER_URL` env var if set (test/dev override), else `/opt/classpad/server_url` (written once by `install.sh` from the same env var, mirroring the `machine_id` file pattern) — never a hardcoded address, matching the "Network & Deployment Context" requirement below. **The button grid is never blanked by a poll result** — an enabled-plugins list that matches nothing installed locally (a fresh/misconfigured server profile, or a stale cache) is deliberately left un-applied rather than clearing the current grid; on a 5-year-old's kiosk with a teacher who can't debug it, a stale-but-populated grid is far preferable to an empty screen. Verified on real hardware against a stub HTTP server (not the real Flask server, which wasn't reachable from this host in this session): config-change reordering with no restart, `force_home` killing the running child and returning to the launcher with a `force_home_ack` telemetry POST observed, cache fallback when the stub was killed, and the empty-reconciliation case leaving the grid untouched — including a fresh-process-start with the server down *and* a cache that reconciles to nothing, which still shows the full local plugin set rather than blanking (the initial grid build always comes from a direct local scan, never from cache).
  - **Poll scheduling uses `None` ("never polled yet") instead of `0.0`** — fixed 2026-08-09. Using `0.0` with `time.monotonic()` (whose origin is boot) caused the first poll to wait until uptime reached the interval. See HARDWARE-NOTES.md for full details.
- `process_manager.kill_all()` (called directly from the poller on `force_home`, not by shelling out to `scripts/recovery.sh`) and `recovery.sh` are only equivalent because their kill lists are kept in sync by hand — both files already carry a "must match" comment; a future plugin added to one and not the other silently reintroduces the same un-killable-process bug the Xylophone plugin hit (see "Process kill list" below).

### Launcher visual design
**"Soft pastel & calm" redesign, 2026-08-03** — pastel palette (Ink/Paper/Border/Sage colors), Quicksand font, page-flip animations, hover-only description subtext. See **DESIGN-TOKENS.md** for complete palette, typography, and implementation details.

### Plugin System
Each app is a plugin — a zip archive containing:
```
my-plugin/
  manifest.json      # metadata, launch command, icon path, version
  icon.png           # 256x256 icon
  [app files]        # optional: scripts, HTML, assets
  install.sh         # optional: run once on install
```

`manifest.json` schema:
```json
{
  "id": "tuxpaint",
  "name": "TuxPaint",
  "version": "1.0.0",
  "type": "app",
  "launch_command": "/usr/bin/tuxpaint",
  "icon": "icon.png",
  "description": "Drawing and painting app"
}
```

**Fields (all types):**

| Field | Required | Notes |
|---|---|---|
| `id` | yes | Lowercase, matches `^[a-z0-9][a-z0-9-]*$`. Used as the install directory name and in the process kill list. |
| `name` | yes | Display name shown on the button. |
| `version` | yes | `major.minor.patch`, e.g. `1.0.0`. |
| `type` | yes | One of `app`, `website`, `custom`. |
| `icon` | yes | Path to a 256x256 PNG, relative to the plugin directory. |
| `description` | yes | Short human-readable description. |

**Type-specific fields:**

| Field | Required for | Notes |
|---|---|---|
| `launch_command` | `app`, `custom` | Shell-like string, e.g. `"/usr/bin/tuxpaint --fullscreen=yes"`. Split with `shlex.split()` and passed as an argv list with `shell=False` — no shell is ever invoked, so this is safe to author with normal-looking flags. |
| `url` | `website` | Target URL. |
| `chromium_flags` | `website` (optional) | Shell-like string of extra flags appended to the base Chromium flag set, e.g. `"--force-device-scale-factor=1.25"`. Same `shlex.split()` rule as `launch_command`. |

**Security:** plugin zips are trusted-admin input, not arbitrary uploads — `install.sh` runs with the same privileges as the install process (expected: root), so anyone who can push a plugin owns every machine. `plugin-install.sh` must reject archive entries containing `..` or absolute paths before extraction (path traversal), regardless of whether extraction uses `unzip` or Python's `zipfile`. It must also validate the manifest's `id` field against the `^[a-z0-9][a-z0-9-]*$` pattern *before* using it to build any filesystem path (e.g. the install target or an `rm -rf` target) — a malicious or malformed `id` (`../../etc`, empty string, `a/b`) is a second, independent path-traversal vector alongside archive entry names. Plugin upload is admin-portal-only (see Central Server / Admin Portal below) — there is no public or unauthenticated upload path.

**Known fixes (see HARDWARE-NOTES.md for details):**
- Plugin permissions: `chmod -R a+rX` after install (fixed 2026-07-31)
- Corrupt icon handling: `plugin_manager.validate_manifest()` now validates icons with `pygame.image.load()` (fixed 2026-08-03)

**Plugin deployment daemon (Phase 10), added 2026-07-31.** `scripts/plugin_deploy.py`, run by `system/systemd/classpad-plugin-deploy.timer` (`OnUnitActiveSec=5min`) via a `Type=oneshot` service — deliberately a separate **system-level** (root) systemd unit, not folded into the Phase 9 launcher poller thread. Plugin `install.sh` scripts need root by design (see Security above), but the launcher itself runs as the unprivileged `classpad` kiosk user and should stay that way; giving `classpad` narrow `NOPASSWD` sudo for just `plugin-install.sh` was considered and rejected, since that script's entire job *is* running arbitrary admin-trusted code as root — scoping sudo to it scopes nothing. Polls `GET /plugins/`, compares versions against what's installed locally (any difference, not just "catalogue is newer", triggers a reinstall — so a rollback still converges), downloads+installs new/changed plugins one at a time via `plugin-install.sh`, and skips the entire run if `/tmp/classpad_activity` is non-empty (a plugin install does `rm -rf` on the target directory first, which would delete files out from under a process actually running from it). **No signalling to the launcher when a plugin lands** — Phase 9's `run_poller()` already calls `scan_plugins()` fresh every 30s, so a newly-installed plugin shows up in the button grid on its own; confirmed end-to-end on real hardware with zero IPC between the two processes. Don't add a signalling mechanism later; the decoupling is intentional, not a gap.

For website buttons:
```json
{
  "id": "phonics-site",
  "name": "Phonics Game",
  "version": "1.0.0",
  "type": "website",
  "url": "https://example.com/phonics",
  "icon": "icon.png",
  "chromium_flags": "--force-device-scale-factor=1.25"
}
```

**"Terminal" (`plugins/terminal`)** — staff-only `xterm` recovery shell, added 2026-08-12. Excluded from `seed_plugins.py` (never auto-deployed). Must be manually uploaded via admin portal. Installs `xterm` on first deploy. Never enable on unsupervised machines.

**"Luanti Solo" (`plugins/luanti-singleplayer`)** — drops straight into a persistent local world via `luanti --go --world <path>`. Key details: creates world/config on first run under `$HOME`, uses `bind_address = 127.0.0.1` to keep server loopback-only, runs genuinely fullscreen (has reachable Escape → Exit affordance).

### App Launching
- All apps launched via `subprocess.Popen`
- Launcher tracks the process and detects when it exits
- **Launches on `pygame.MOUSEBUTTONUP` (release), not press** — prevents Openbox pointer freeze (see HARDWARE-NOTES.md)
- **For `type: website`:** Chromium with `--app=URL --start-maximized --no-first-run --disable-session-crashed-bubble --disable-features=TranslateUI --overscroll-history-navigation=0 --disable-pinch --incognito`
  - Do NOT use `--kiosk` — it overrides EWMH struts and covers the bar
  - `--app --start-maximized` respects the strut and keeps the bar visible
  - F11 blocked via Chromium managed policy `FullscreenAllowed: false` in `system/chromium/policies/managed/classpad-policy.json`
- **Website navigation containment:** Still open — needs `URLAllowlist` once curated site list is decided (see `pre-build-decisions.md` §3)
- **For `type: app`:** launches binary directly. Apps with reachable exit affordance may run in native fullscreen mode
- **For `type: custom`:** launches local Python/HTML app from plugin directory
- **Security:** `launch_command` from server manifest must be invoked as argv list with `shell=False` — never interpolate into shell string

### Central Server
- **Docker container** on local school network server
- **Python Flask** web app
- **SQLite** database (mounted as Docker volume for persistence)
- Exposes:
  - `GET /config/<machine_id>` — returns JSON config for a machine (the shared plugin profile, layout order, `force_home`, global `background`)
  - `GET /plugins/` — plugin catalogue
  - `GET /plugins/<id>/download` — download a plugin zip
  - `GET /background/image` — download the current global background artwork (404 if none set)
  - `POST /telemetry/<machine_id>` — receives last-seen, current activity, errors, and the client's ack of a handled `force_home`
  - Web admin portal at `/admin`
- **One shared plugin profile, not per-machine assignment — decided 2026-07-31**, revisited while reviewing an admin-portal design mockup. Every machine's `/config` returns the identical enabled/ordered plugin list; there is no per-machine plugin layout and no plan to add one. This matches the actual use case (one classroom, one shared app set) and keeps the admin portal to a single "edit the profile" screen instead of a per-machine assignment UI. `force_home` stays per-machine — it's a real command aimed at one box, not part of the profile.
- **Machines have an admin-set friendly `display_name`, separate from their hostname.** The hostname (`CPad<serialnumber>`, see Network & Deployment Context) stays the machine's real identity server-side — free, unique, needs no coordination at image time — but isn't something a teacher should have to read off a screen. `display_name` (e.g. `blue-3`) is optional, admin-editable in the portal, shown in place of the hostname there, and meant to match a physical sticker on the machine. The client never sees or sends its own `display_name`.
- **Machines-page "Last seen" shows a friendly relative time, not a raw ISO timestamp, added 2026-08-05.** `admin.py`'s `_relative_time()` buckets by age (`<60s` → `Ns ago`, `<60m` → `Nm ago`, `<24h` → `Nh ago`, else `Nd ago`) — a teacher glancing at the roster wants "3m ago", not to parse a timezone-aware ISO string. Purely a display concern, independent of `_machine_status()`'s online/stale/offline bucketing just above it even though the breakpoints rhyme — one decides a status pill's colour, the other just formats text, and conflating them would make a future change to one silently affect the other. The exact ISO timestamp isn't lost, just deprioritized — it's still in the cell's `title` attribute (hover to see it).
- **Admin portal "Config" page (renamed from "Plugins", 2026-08-03).** Nav label and page heading changed to "Config" to reflect that the plugin catalogue/profile is now one of three subsections on the same page — the underlying blueprint/routes/endpoint names (`admin.plugins`, `/admin/plugins`) deliberately stayed as-is; "Plugins" reads fine as a subsection label once it's not the whole page. The reorder mechanism stayed the plain up/down form buttons (no JS) — a deliberate call to preserve the existing no-JS-admin-portal decision from 2026-07-31 rather than add drag-and-drop.
  - **Website tile creator**: a form (name, URL, icon, optional Chromium flags, "add immediately" checkbox) that builds a `type: website` manifest + zip server-side (`admin.py`'s `create_website_plugin`) and runs it through the same `upsert_plugin`/zip-storage path as a manual `.zip` upload — just generated from form fields instead of requiring the admin to hand-assemble a zip. `id` is slugified from the name, de-duplicated (`-2`, `-3`, ...) against the existing catalogue. **The icon must be a decodable image** — this was originally documented as unvalidated (matching the zip-upload path, on the grounds that plugin content is admin-trusted input either way), but that stopped being true on 2026-08-03: both routes build their manifest via `plugin_manager.load_manifest`, whose `validate_manifest` now actually decodes the icon with `pygame.image.load()`, so both reject undecodable icon bytes. That's the right boundary and is now deliberate rather than incidental — an icon that reaches a machine crash-loops the launcher (see the 2026-08-03 bug under Plugin System), and the portal is the cheapest place to catch it. Regression tests: `tests/server/test_server_admin.py::test_upload_rejects_undecodable_icon` and `test_create_website_plugin_rejects_undecodable_icon`. **Found 2026-08-09** — the four admin tests covering these two routes had been carrying placeholder icon bytes since before that fix, so they failed anywhere Flask and pygame are installed together, which is exactly the Docker image's configuration; they'd only ever passed because neither dev host runs both (the 11e has no Flask, and the server host runs the suite outside the container). Both suites now share one real 1x1 PNG (`tests/assets.py`).
  - **Background (global, not per-machine)**: a `settings` table (single row) holds `background_color` (hex) and `background_image_filename`; both surface in `get_config()`'s new `background` key for every machine identically, matching the "one shared profile" philosophy rather than reopening per-machine assignment. An uploaded image always takes priority over the solid colour when both are set. Each re-upload gets a fresh random filename (`background-<token>.png`) specifically so `image_version` (just the filename itself, not a separate version column) changes even if the admin re-uploads a file with the same original name — that's what the client uses to detect "redownload this."
  - Client-side: `launcher/config.py`'s `run_poller()` now takes an optional `background_queue` (same maxsize=1, main-thread-owns-SDL handoff convention as the existing plugin `update_queue`) and downloads/caches the image to `/opt/classpad/background_image.png` (atomic tmp-then-rename) only when `image_version` changes. `launcher/main.py` applies the last-cached background immediately at startup (from `config_cache.json`, same "don't flash the default while waiting for the first poll" reasoning as the plugin grid) and re-applies on every queued update thereafter.
  - **Lock to App (global, not per-machine), added 2026-08-05.** `settings.lock_to_app` (nullable plugin id) — same single-row-settings, same-value-for-every-machine pattern as background above, matching "locks all devices" rather than reopening per-machine control. `admin.py`'s `set_lock_to_app`/`clear_lock_to_app` routes (Config page, new "Lock to App" section) only ever accept an id that's currently an *enabled* catalogue entry — re-validated server-side, not trusted from the form, same rule as `set_background_color`'s theme lookup. Disabling or deleting the currently-locked plugin also clears the lock (`toggle_plugin`/`delete_plugin` both check for this) rather than leaving it pointed at a dead/inactive id. `get_config()` exposes it unfiltered by `enabled` (unlike the `plugins` list) specifically so the client can still tell what it *was* locked to and fail safe if that id stops resolving locally — see below.
    - **Client-side (launcher):** `launcher/config.py` gained a third maxsize=1 queue (`lock_queue`, same handoff convention as `update_queue`/`background_queue`) and `LOCK_STATUS_FILE` (`/tmp/classpad_lock_to_app`) for bar.py to read cross-process. `_apply_lock`'s change-detection sentinel is `object()`, not `None` — `None` is the legitimate "not locked" value, so starting the poller's `last_lock_state` at `None` would make a first poll that finds the server already-unlocked look like "no change" and never reach the queue, stranding a machine that booted with a stale locked cache (regression test: `test_run_poller_notifies_unlock_even_though_it_matches_the_sentinel_default`). `launcher/main.py`'s `_resolve_lock(plugins, lock_id)` looks the id up against what's actually installed locally and returns `None` — falling back to the normal grid, never a blank/frozen kiosk — if it doesn't resolve (not yet deployed to this machine, stale id), same "never leave a child stuck on a broken screen" reasoning as `reconcile_plugins`'s empty-result handling. When locked, the main loop skips the grid/pager entirely and just launches the locked plugin, blocks in `wait_for_exit()`, and relaunches immediately when it exits — checking `lock_queue` (non-blocking) each time round for a since-changed/cleared lock, but only ever at that boundary (a running child is never interrupted mid-session, matching the rest of this project's poller reconciliation). A newly-activated lock reaches an idle grid immediately too (drained once per frame, not just at a click) rather than waiting for the next user click. Applied from `config_cache.json` immediately at startup, same as background — a reboot mid-lock comes back locked without waiting on the first poll.
    - **Full-screen "locked" reload message, same day.** Without it, the gap between the locked app closing and the relaunch actually covering the screen again just showed whatever pygame last drew (the grid, or nothing at first boot) — reads as a glitch, not the deliberate state it is. `main.py`'s `_draw_lock_screen()` renders a centred padlock icon, "Locked to `<plugin name>`", the admin portal URL (`{get_server_url()}/admin` — reuses the same URL the bar's info panel already shows), and a muted "Reloading…" line, then flips once right before every `process_manager.launch()` call in the lock branch (covers both the very first entry into lock mode and every subsequent relaunch after a quit, not a special case for either). Icon is hand-drawn with `pygame.draw` (rect + arc), not an emoji glyph — Quicksand doesn't cover that Unicode range, same reasoning `bar.py` already hand-draws its home/speaker/battery icons instead of relying on font glyph coverage. One render+flip, not a loop: the content just sits on screen untouched until the relaunching app's own window maps over it, matching this file's existing "cheap, not continuously redrawn" bias elsewhere (page-flip transition, hover-only description). Reuses `button.py`'s palette constants directly (same rendering stack, unlike bar.py's separate Cairo stack) rather than redefining them.
    - **Bar:** `bar.py`'s `_tick_lock` polls `LOCK_STATUS_FILE` once a second and greys out (`set_sensitive(False)`) the Home button while it's non-empty, same "disabled at a boundary" treatment `pager.py` already gives its arrow buttons — Home doesn't lead anywhere while locked (quitting or Home-killing the app just relaunches it, per main.py above), so a live-looking clickable button would be misleading. This is cosmetic only: Home still functions as a kill signal underneath (`recovery.sh`, unchanged) whether or not the button is sensitive, and the emergency recovery hotkey is untouched either way — both are expected to just cause the same immediate relaunch, which is the intended "until admin turns off" behaviour, not a bug.
    - **Machines-page warning banner, added same day.** A lock is easy to forget about once set, and a teacher looking at the Machines roster wondering why every machine looks "stuck" shouldn't have to go check the Config page to find out why — `admin.machines()` now also reads `get_settings()` and renders a full-width warning banner (same warn/amber tokens as the Config page's `.lock-active`, just page-width) with a quick Unlock button when a lock is active. `clear_lock_to_app` checks `request.referrer` (not trusted as a redirect target, just compared against `url_for("admin.machines")`) so unlocking from the banner bounces back to Machines instead of always landing on Config.
    - **Timed lock (2h / 24h / indefinite), added same day.** `settings.lock_to_app_expires_at` (nullable ISO timestamp), migrated the same idempotent way as `lock_to_app` itself. `models.LOCK_DURATIONS` is a curated fixed set (not a freeform hours field) — same "typo-proof" reasoning as `BACKGROUND_THEMES`, since a bad number here locks a classroom out for a nonsense span with no easy undo if the admin isn't back at a computer; `set_lock_to_app`'s route re-validates the submitted key against it, same rule as the theme lookup. **Expiry is enforced entirely server-side and never reaches the client.** `models.get_settings()` lazily clears an expired lock on every read (checked against `datetime.now(UTC)`, no scheduler/cron — every machine already polls `/config` every 30s, so an expired lock is caught on the next poll regardless of whether anyone's looking at the portal) rather than running a background sweep, matching the fact that there's no job-scheduling infra anywhere else in this project. `get_config()` was refactored to call `get_settings()` (previously ran its own duplicate query) specifically so this lazy-expiry logic isn't duplicated — and `get_config()`'s response still only ever carries `lock_to_app` as a bare id-or-null, exactly as before this feature existed; `lock_to_app_expires_at` is deliberately never added to that response (regression test: `test_lock_to_app_expiry_is_never_exposed_to_the_client`) — a machine has no way to know a duration was even picked, only that the lock disappeared, indistinguishable from a manual admin unlock. This was a deliberate design call, not an oversight: expiry is an admin-portal-only concern, kept entirely server-side rather than teaching the client anything new.
    - **Migration note:** `settings.lock_to_app` was added after a real server (this project's own dev/test box) had already been deployed with the old schema — `CREATE TABLE IF NOT EXISTS` is a no-op against a `settings` table that already exists without the column. `models.init_db()` now runs a small idempotent `_ensure_column` (`PRAGMA table_info` check, `ALTER TABLE ADD COLUMN` only if missing) on every startup, verified against that same real deployed DB (10 pre-existing catalogue rows intact, column added, no data loss) rather than just in a fresh test DB.
  - **Plugin table: delete (website tiles only) + enable/disable colour coding, added 2026-08-03.** `admin.py`'s `delete_plugin` route (`models.delete_plugin`) hard-removes a catalogue row and its zip — gated to `type == "website"` only, rejecting `app`/`custom` types even if the route is hit directly. Reasoning: website tiles are wholly admin-authored (the create-website form or a hand-built zip of the same shape), so losing the catalogue entry is trivially recreated; the uploaded app set (TuxPaint, GCompris, ...) is the curated/vetted catalogue and has no delete path on purpose, so a stray click can't drop one. Like `toggle_plugin_enabled`, deleting an enabled plugin renumbers the remaining enabled positions. Deleting from the catalogue does **not** uninstall it from machines that already have it locally — same as Phase 10's `plugin_deploy.py` never removing vanished-from-catalogue plugins, out of stated scope; a deleted tile just stops being offered/enabled going forward. The Enable/Disable button is coloured by current state, not by the action it performs (`.toggle-btn.is-on`/`.is-off` in `admin.css`, reusing the existing `--good`/`--critical` tokens from the machines page's status pills) — green means "live right now" regardless of whether the button itself says Enable or Disable, so the table reads at a glance without hovering to check position/row styling.
- **Fresh-install catalogue seeding (`server/seed_plugins.py`), added 2026-08-05.** Decided: for image finalization, every curated plugin built so far should already be in a brand-new server's catalogue and already installed on every machine (via the existing plugin-deploy timer, which pulls the *whole* catalogue regardless of enabled state) — so turning an app on in the admin portal is a pure `/config` flag flip with no network install wait, not something a teacher has to wait on. Run from the Docker `CMD` before gunicorn starts, on every container start, not just the first: `models.catalogue_is_empty()` gates it, so it's a genuine no-op (skips reading manifests, zipping, and the DB write entirely) once the catalogue has any rows at all — verified on real hardware against the actual deployed server, which already had 10 admin-uploaded rows, and separately verified the insert path itself in an isolated throwaway container/data dir (12 rows: 8 enabled at positions 0–7, 4 disabled at `position=NULL`, all 12 zips written, second invocation correctly skips). Deliberately not wired into `create_app()`/`init_db()` itself — every test builds a fresh app against an empty DB (`tests/server/conftest.py`) and would otherwise get silently seeded too, changing what "empty catalogue" means throughout the existing test suite. Default-enabled (positions 0–7, in this order): tuxpaint, tuxtype, tuxmath, gcompris, coolmathgames, wordprocessor, xylophone, libreoffice-writer. Default-disabled but present (so enabling later is instant): libreoffice-calc, libreoffice-impress, luanti, luanti-singleplayer, cheese — matches each one's own "not yet vetted"/camera-access caveat. This list is a human decision recorded here, not inferred from `plugins/`'s contents — a plugin absent from both lists (`memory-game`/`storybook`/`emotion-checkin`, currently placeholder-only) is simply skipped by the seed, still available for a manual admin-portal upload later. `luanti-singleplayer` ("Luanti Solo") was added 2026-08-05 alongside the plain `luanti` tile — see "Plugin System" below for what makes it a genuinely separate tile rather than a duplicate. `terminal` (added 2026-08-12, see "Plugin System" below) is absent from both lists too, but deliberately, not because it's unfinished — it's a working plugin that must never auto-deploy to a fleet.
  - **Binaries are a separate concern from the seeded catalogue entry.** Seeding only delivers the plugin *bundle* (manifest+icon zip) to `plugins_dir()`/`plugin_deploy.py` — it says nothing about whether the underlying program is actually installed on a given machine. Found while building this: only `libreoffice-writer` was installed on the dev/test hardware, so Calc/Impress showed greyed out in the LibreOffice Start Center despite having valid, catalogued plugin tiles. Fixed by adding all the curated apps' packages to `scripts/install.sh`'s apt dependency list (step 1/13) — see "Required packages" above — so a freshly imaged machine has every binary the seeded catalogue's tiles need, whether or not that tile is enabled yet.
  - **Also found and fixed while building this: `server/requirements.txt` was missing `pygame`, and `server/Dockerfile`'s CMD broke under `sh`.** `server/routes/admin.py` (existing, pre-dates this work) already imported `launcher.plugin_manager` for manifest validation, and that module has done a module-level `import pygame` since the 2026-08-03 corrupt-icon fix — but `pygame` was never added to `server/requirements.txt`, so every gunicorn worker in a container built from this Dockerfile crash-looped on `ModuleNotFoundError`. (Found independently in two places the same day: this session, and a parallel session building `server/quickstart.sh` — same root cause, same fix, merged together.) Confirmed pygame's PyPI wheel bundles its own SDL2 (no extra `apt` packages needed) and that `pygame.image.load()` works with no display set, matching how `scripts/plugin_deploy.py` already relies on the same module as root with no X session. Separately, switching the Dockerfile's `CMD` to shell form (`sh -c "... && exec gunicorn ..."`, needed to run the seed script first) broke on its own: `sh` in the `python:3.12-slim` image is `dash`, not `bash`, and dash parses the bare `()` in `server.app:create_app()` as a subshell — found on the real deployed server immediately after the previous fix (`sh: 1: Syntax error: "(" unexpected`, container failing to start at all), fixed by single-quoting the factory string in the `CMD` array.

### Staff Recovery / Recovery Model
`recovery.sh` has two modes, since it now has two different callers with different needs (split 2026-08-02 — see below):
- **Default (no args):** kills all known child processes by name only. This is what `bar.py`'s Home button shells out to (`_on_home_clicked`) for the routine "go home" path — killing the tracked child is enough to unblock the launcher's `wait_for_exit()` and send it home, and a normal Home click has no reason to touch the bar or launcher that's handling the click.
- **`--full`:** does the same child-process kill, then also force-kills the bar and launcher themselves (`systemctl --user kill --signal=SIGKILL classpad-bar.service classpad-launcher.service`, added 2026-08-02) so both come back fresh via their own `Restart=always`. Uses `systemctl kill`, not `stop`/`restart`, so it doesn't wait on the normal stop lifecycle's timeout — same reasoning as the SIGKILL-not-SIGTERM choice below, this is the emergency path and can't depend on a graceful shutdown. Only the xbindkeys emergency hotkey passes `--full` (`system/xbindkeys/xbindkeysrc` invokes `recovery.sh --full`) — **bug found and fixed on real hardware (2026-08-02):** before this split, Home reused the same script the hotkey used, so every routine Home click also SIGKILLed and visibly restarted the bar; the split was needed the moment the bar/launcher force-kill was added, not just for the emergency path.

Two-layer recovery system:
1. **xbindkeys** daemon running at X session level — listens for `Ctrl+Alt+Shift+Escape` regardless of which app is in front, runs `recovery.sh --full` (see above).
2. **Admin portal** "Return to Home" button per machine — sets a flag in config response, machine detects it on next poll and clears all child processes via `process_manager.kill_all()` directly (not `recovery.sh` — see "Process kill list" under Pygame Launcher above for why the two kill lists must be kept in sync by hand). (This path does not reload the bar/launcher — it's a routine "go home" signal handled cooperatively by the running launcher process, not an emergency force-kill.)

This hotkey is the actual safety net for a child stuck in a fullscreen app (the bar itself is covered in that case — see Persistent Bar above), and now also the recovery path if the bar or launcher process itself gets wedged (e.g. the stuck-pointer-grab class of bug, see App Launching below) rather than just a child app. **Verified on real 11e hardware:** the Phase 2 gate (2026-07-30) confirmed the underlying mechanism — a generic modifier+key xbindkeys binding (tested as `Ctrl+Shift+F12`), both via synthetic (`xdotool key`) and a real physical keypress, fires correctly through GCompris-qt and TuxMath while each is genuinely fullscreen and focused, since neither establishes a blocking active keyboard grab. The final combo was changed in Phase 6 (2026-07-30) from an F-key to `Ctrl+Alt+Shift+Escape` — F12 requires the Fn key on a lot of laptop keyboards, which is exactly the kind of thing that trips up non-technical teaching staff in an actual emergency — and re-verified on real hardware against TuxMath fullscreen with the real `recovery.sh` wired up. Both TuxPaint/TuxMath-style apps also have a clean exit path reachable by the target age group (Escape repeatedly, or an on-screen X/close affordance), so the hotkey is an emergency fallback, not the routine way out.

Note `recovery.sh` sends `SIGKILL` (`pkill -9`), not the default `SIGTERM` — confirmed on real hardware that TuxPaint catches `SIGTERM` and shows an "unsaved changes?" save dialog instead of exiting. An emergency recovery path can't depend on the stuck app cooperating with a graceful shutdown.

Process kill list: `chromium`, `tuxpaint`, `tuxtype`, `tuxmath`, `gcompris-qt`, `xylophone`, plus any processes launched from plugin install.sh scripts. (Corrected from `gcompris` — Debian trixie only ships the Qt/QML rewrite, `gcompris-qt`; the classic GTK `gcompris` package no longer exists.) Each plugin manifest that spawns a long-running process outside `launch_command` itself (e.g. a bundled local server) must declare its process name explicitly — the kill list cannot infer names for arbitrary future plugins. **Found on real hardware (2026-07-31), building the Xylophone plugin (Phase 14):** any `custom`-type plugin invoked as `python3 <script>` shows up in `ps`/`pkill` as `python3` — indistinguishable from the launcher's and bar's own processes (both are also literally `python3`), so it can't just be added to the kill list by its interpreter name without also matching (and killing) the launcher/bar. `plugins/xylophone/app/xylophone.py` renames itself via `ctypes`/`prctl(PR_SET_NAME)` at startup so it gets its own kill-list entry (`xylophone`) instead. Any future Python-based `custom` plugin needs the same treatment.

### Provisioning / Imaging
**Clonezilla golden-image cloning, decided 2026-08-09.** Supersedes the preseed-USB approach (v1 2026-08-06, removed the next day; v2 2026-08-07, described below under "What happened to the preseed path"). Chosen for a plain practical reason: the 11e fleet only has **USB 2.0**, so a per-machine netinst install is bottlenecked on the stick, while a Clonezilla restore pulls the image over the LAN from the server and the USB carries nothing but Clonezilla Live itself. It also carries the school WiFi credentials, every installed package and all the hard-won fixes in this file forward as *already-working state* rather than re-deriving them per machine.

**The model: one golden machine, sysprepped, imaged, restored, self-personalising on first boot.**
1. Build one machine fully (`scripts/install.sh`, WiFi joined, everything verified working).
2. Run `scripts/sysprep.sh` on it, then **power off — do not reboot** (see below).
3. Take a whole-**disk** Clonezilla image (`device-image` → `savedisk`) to the server.
4. Restore that image onto each machine over the LAN.
5. Each restored machine renames itself on first boot, with nothing for the operator to do.

- **`scripts/set-machine-hostname.sh` is what makes step 5 work**, and is the only genuinely per-machine step in the whole process. It derives `CPad<serial>` from the machine's own SMBIOS serial via `dmidecode` and applies it to `/etc/hostname`, the live hostname, `/etc/hosts`' `127.0.1.1` line, and `/opt/classpad/machine_id`. Extracted from `install.sh`'s old inline step 11 so there is one implementation shared by both callers (same reasoning as the `wifi-configure.sh` extraction), and installed as `classpad-hostname.service` (`system/systemd/`), a `Type=oneshot` unit ordered `Before=network-pre.target display-manager.service` — so the DHCP request carries the right name and the launcher never polls the server under the golden machine's identity.
  - **Why the hostname specifically:** it *is* the machine's identity to the server — `launcher/config.py`'s `get_machine_id()` is just `socket.gethostname()`. A fleet of clones that all keep the golden name collapses into a single row in the admin portal: every machine's telemetry overwrites the same row, and a "Return to Home" aimed at one machine is delivered to all of them. (`/opt/classpad/machine_id` is only a written record — nothing reads it — but it's kept in step so anyone reading it by hand while diagnosing a machine isn't misled.)
  - **Runs on every boot, not once behind a marker file.** A marker is one more thing to get out of sync with the golden image: sysprep would have to remember to clear it, and restoring a non-sysprepped image would carry the golden machine's marker and never personalise at all. Re-deriving costs one `dmidecode` call and writes nothing when the name already matches. The deliberate consequence is that a hostname set by hand is reverted on the next boot — that's intended, since per-machine friendly naming is the admin portal's server-side `display_name` field, which never touches the machine.
  - Never fatal: firmware reporting no usable serial logs a warning and leaves the hostname alone rather than failing the boot, same best-effort posture as `wifi-configure.sh`.
- **`scripts/sysprep.sh` covers what a whole-disk clone duplicates but shouldn't.** `/etc/machine-id` (truncated, not deleted — systemd treats empty-but-present as uninitialised and generates a fresh one at boot; this is also what makes `ConditionFirstBoot=yes` available to anything that wants it later), the non-symlink `/var/lib/dbus/machine-id`, SSH host keys, `/var/lib/systemd/random-seed`, NetworkManager DHCP leases, and classpad runtime state (`config_cache.json`, `machine_id`, the cached background image). It also removes `/opt/classpad/documents` — children's saved word processor stories from testing on the golden machine, which is a privacy problem as much as a tidiness one given that directory holds a child's name and free text.
  - **A duplicated `/etc/machine-id` is the one that actually bites.** systemd documents it as required to be unique per host, and it seeds the D-Bus machine ID, journald's log identity, and DHCP DUID/client-identifier generation. A fleet sharing one surfaces as intermittent DHCP lease collisions, which present as flaky WiFi rather than as a cloning problem — expensive to diagnose from the symptom.
  - **It deliberately does not touch the NetworkManager connection profiles.** Carrying the school WiFi credentials into every clone is a main reason imaging beats reinstalling per machine; wiping them would throw that away. Regression test: `tests/test_sysprep.py::test_keeps_the_wifi_connection_profile`.
  - **Power off after sysprep, never reboot.** A reboot regenerates `machine-id` and re-derives the hostname from the golden machine's own serial, putting exactly the identity sysprep just removed straight back into the image about to be taken. The script prints this in its closing banner and supports `CLASSPAD_SYSPREP_POWEROFF=1` to remove the chance of getting it wrong; it also sets the hostname to the diagnostic value `classpad-golden`, so a fleet machine still answering to that name is visibly one where `classpad-hostname.service` didn't run.
- **Save the whole disk, not a partition.** `savedisk` captures the GPT, the EFI system partition and the MBR gap; a `saveparts` of the root filesystem alone restores to a machine with no partition table, no ESP and no bootloader, i.e. one that will not boot. Targets must boot UEFI (the image is GPT/UEFI, with `efi-nvram.dat`) and have a disk at least as large as the golden machine's unless the restore is told to resize proportionally.
- **Mixed 3rd-gen (20G9S05P00) and 5th-gen (20LRS04R00) 11e hardware is expected to share one image** — both are x86_64 with a stock Debian generic kernel — but this is reasoning, not a verified result. Restore onto one machine of the *other* generation from the golden machine's and confirm it boots to the kiosk before imaging the fleet.
- **Tests:** `tests/test_set_machine_hostname.py` and `tests/test_sysprep.py` run both scripts against synthetic filesystem trees via each script's `CLASSPAD_TEST_ROOT` seam (with a fake `dmidecode` on `PATH`, same idiom as `tests/test_wifi_configure.py`'s fake `nmcli`) — covering the clone-carrying-the-golden-hostname case, idempotency across repeated boots, the no-usable-serial path, and every sysprep removal including the ones that must *not* happen.
- **Not yet run end-to-end on real hardware.** The golden image itself has been taken; the sysprep + first-boot-rename path above has unit coverage but no real restore behind it. See TODO.md Phase 16.

**Preseed path** (superseded but kept): `preseeds/classpad/preseed.cfg` and `scripts/build-provisioning-usb.*` are still in the tree and work, but are no longer the chosen approach. Two bugs found during preseed development are in `install.sh` itself and remain live fixes: `enable_and_start_if_live()` (systemd in chroot) and `deb cdrom:` source stripping. See HARDWARE-NOTES.md and git history around `c788244`..`d09d37a`.

**Core provisioning scripts** (independent of approach): `scripts/install.sh`, `scripts/wifi-configure.sh`. WiFi profile is carried in the golden image, so `wifi-configure.sh` only runs once during golden-machine build.

---

## Open Risks — Verify Before Building Further

**Resolved risks** (struts vs. fullscreen, recovery hotkey, Chromium F11) — see HARDWARE-NOTES.md for details.

**Still open:**
- **Website in-page navigation containment is undecided.** The managed policy needs a `URLAllowlist` once the curated site list exists — not yet decided, see `pre-build-decisions.md` §3.
- **Plugin trust model.** Plugin zips can carry an `install.sh` that runs with elevated privileges. Treat plugin upload as admin-only, trusted-input operation (enforced in admin portal) — no sandboxing of plugin code in this design.
- **Imaging/provisioning strategy — Clonezilla golden-image cloning, not yet verified end-to-end.** See "Provisioning / Imaging" section. Golden image taken, scripts have unit coverage, but no real restore verified yet. Watch for: cross-generation hardware compatibility, `classpad-hostname.service` ordering before NetworkManager.
- **`install.sh`'s deploy rsync can silently delete server-deployed plugins** — not yet fixed. `rsync -a --delete` excludes several files but not `plugins/`, so dynamically-installed plugins are removed on re-deploy. Not destructive (`plugin_deploy.py` reinstalls), but needs decision on fix.

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| OS | Debian 13 (Trixie) |
| Window manager | Openbox (X11 only — no Wayland) |
| Display manager | LightDM (auto-login, no password) |
| Persistent bar | PyGTK (python3-gi, GObject Introspection) |
| Launcher | Pygame |
| Server | Python Flask in Docker |
| Database | SQLite |
| Browser (kiosk) | Chromium (`--app` mode, not `--kiosk`) |
| Service management | systemd |
| Key binding | xbindkeys |
| Email relay | Unauthenticated SMTP relay (inside school WAN) |
| Content filtering | Zscaler (school network, pre-existing) |
| Python version | 3.11+ |
| Audio | Plain ALSA (`amixer`) — confirmed no PulseAudio/PipeWire on the target image |

---

## Key Design Decisions (Do Not Re-debate)

- **Pygame for the launcher, not a browser** — avoids browser artifacts, crash dialogs, and address bar exposure to children
- **PyGTK bar with EWMH struts** — always-on-top on the home screen and over non-fullscreen apps. Does not survive genuinely fullscreen children (verified on real hardware); the recovery hotkey is the safety net for those, not the bar. See "Recovery model" under Staff Recovery.
- **No "Call Teacher" feature** — cut from scope. The teacher is physically present in the classroom; a dedicated hardware hotkey for this was considered and rejected since there's no way to reach it during a fullscreen app anyway (same limitation as the bar).
- **Chromium `--app` not `--kiosk`** — `--kiosk` overrides struts and hides the bar. `--app` mode removes address bar/tabs without going truly fullscreen, so the bar remains visible.
- **No login** — single shared OS user per machine, auto-login via LightDM
- **Plugin system** — apps are zip bundles with a manifest. The launcher is generic and does not hardcode any app names.
- **Local install, central deploy** — apps run locally for performance and offline resilience. The server manages one shared plugin profile that every machine receives — not per-machine assignment (see "Central Server" above).
- **SQLite** — sufficient for this deployment scale
- **Server is local network only** — never cloud-hosted. Student data stays on-premise.

---

## Directory Structure

```
classpad/
├── CLAUDE.md
├── TODO.md
├── conftest.py                 # Puts repo root on sys.path so `tests/` can `import launcher...`/`import server...`
├── launcher/                  # Pygame home screen
│   ├── main.py
│   ├── config.py              # Config loading and server polling
│   ├── button.py              # Button rendering
│   ├── pager.py                # Left/right page arrows + "1 2 3" indicators
│   ├── plugin_manager.py      # Reads installed plugins, builds button grid
│   ├── process_manager.py     # Subprocess launching and monitoring
│   └── assets/
│       ├── fonts/
│       └── sounds/
│           └── click.wav      # Button click feedback, generated via stdlib `wave` (no bundled binary asset)
├── bar/                       # PyGTK persistent bar
│   ├── bar.py                 # Main bar window, EWMH struts, buttons
│   └── assets/
├── server/                    # Central admin server
│   ├── app.py                 # Flask app
│   ├── models.py              # SQLite models
│   ├── routes/
│   │   ├── config.py          # /config/<machine_id> endpoint
│   │   ├── plugins.py         # Plugin catalogue and download
│   │   └── admin.py           # Admin portal
│   ├── templates/             # Jinja2 HTML for admin portal
│   ├── static/
│   ├── Dockerfile
│   └── docker-compose.yml
├── plugins/                   # Plugin bundles
│   ├── tuxpaint/
│   │   ├── manifest.json
│   │   └── icon.png
│   ├── tuxtype/
│   │   ├── manifest.json
│   │   └── icon.png
│   ├── tuxmath/
│   ├── coolmathgames/          # Website-type button — https://www.coolmathgames.com/
│   │   ├── manifest.json
│   │   └── icon.png
│   ├── gcompris/
│   ├── wordprocessor/         # Custom app
│   │   ├── manifest.json
│   │   ├── icon.png
│   │   └── app/               # Flask or HTML5 app
│   ├── memory-game/           # Custom app
│   ├── xylophone/             # Custom app
│   ├── storybook/             # Custom app (served from server)
│   ├── emotion-checkin/       # Custom app — v1/v2 scope not yet confirmed, no TODO phase assigned
│   └── terminal/              # Staff-only xterm shell — excluded from server/seed_plugins.py on purpose
│       ├── manifest.json
│       ├── icon.png
│       └── install.sh         # apt-installs xterm on first deploy
├── system/                    # OS configuration files
│   ├── apt/
│   │   └── apt.conf.d/
│   │       ├── 20auto-upgrades              # Enables APT's periodic update+unattended-upgrade jobs — added 2026-08-07
│   │       └── 52classpad-auto-reboot       # Automatic-Reboot-WithUsers (kiosk is always "logged in"), 03:30 — added 2026-08-07
│   ├── lightdm/
│   │   └── lightdm.conf
│   ├── openbox/
│   │   └── autostart          # Starts bar.service then launcher.service
│   ├── systemd/
│   │   ├── classpad-bar.service                 # user-level (classpad), Restart=always — added 2026-08-02
│   │   ├── classpad-launcher.service           # user-level (classpad), the kiosk itself
│   │   ├── classpad-plugin-deploy.service       # system-level (root) — Phase 10
│   │   ├── classpad-plugin-deploy.timer         # OnUnitActiveSec=5min
│   │   └── classpad-hostname.service            # system-level (root) — renames a restored clone from its own serial
│   ├── xbindkeys/
│   │   └── xbindkeysrc        # Ctrl+Alt+Shift+Escape recovery combo
│   └── chromium/
│       └── policies/
│           └── managed/
│               └── classpad-policy.json   # URLAllowlist — website navigation containment
├── preseeds/                   # Superseded by Clonezilla imaging; kept, still works
│   └── classpad/
│       └── preseed.cfg         # Template — @@USER_PASSWORD_CRYPTED@@ substituted at USB-write time
├── scripts/
│   ├── install.sh             # First-time machine setup
│   ├── plugin-install.sh      # Install/update a plugin from server
│   ├── plugin_deploy.py       # Phase 10 — polls /plugins/, installs new/changed ones, root-only
│   ├── recovery.sh            # Called by xbindkeys to kill child processes
│   ├── wifi-configure.sh      # nmcli WPA2-Enterprise connection-add — called by install.sh's WiFi step
│   ├── set-machine-hostname.sh # CPad<serial> from dmidecode — install.sh + classpad-hostname.service
│   ├── sysprep.sh             # Run on the golden machine before taking the Clonezilla image
│   ├── build-provisioning-usb.sh    # Superseded — preps a Rufus-written USB for unattended install (bash)
│   └── build-provisioning-usb.ps1   # Superseded — same, for the Windows/WSL2 server dev machine (PowerShell)
└── tests/                     # pytest unit tests (run via python3-pytest, apt-installed)
    ├── test_plugin_manager.py
    ├── test_plugin_install.py
    ├── test_plugin_deploy.py
    ├── test_process_manager.py
    ├── test_recovery.py
    ├── test_wifi_configure.py          # Fake nmcli on PATH — checks the actual connection-add args
    ├── test_set_machine_hostname.py    # Fake dmidecode + CLASSPAD_TEST_ROOT synthetic tree
    ├── test_sysprep.py                 # CLASSPAD_TEST_ROOT synthetic tree — what is and isn't wiped
    ├── assets.py                       # Shared MINIMAL_PNG — a real icon both suites can validate
    ├── test_build_provisioning_usb.py  # Fake findmnt + synthetic USB tree — bash script only, no pwsh here
    ├── test_config.py         # Button grid layout math + Phase 9 server polling
    └── server/                # Flask-dependent tests, isolated from the client suite
        ├── conftest.py         # `flask = pytest.importorskip("flask")` at the top —
        │                       # this client host (11e) doesn't have Flask installed
        │                       # by design (server deps live on the WSL2 host); this
        │                       # guard must live in tests/server/conftest.py
        │                       # specifically, not the top-level tests/conftest.py —
        │                       # importorskip in a directory that also collects
        │                       # non-Flask tests turns a graceful skip into a hard
        │                       # collection error for the whole run (verified 2026-07-31)
        ├── test_server_admin.py
        ├── test_server_config.py
        └── test_server_plugins.py
```

---

## Development Environment

Client (launcher/bar, Phases 1-6) and server (Phases 7-10) are developed on
different hosts — decided 2026-07-30, since the server doesn't need or
benefit from running on the 11e hardware, and the Windows machine is
significantly more capable for it. Both work against this same git repo
(`origin` on GitHub); `git push`/`pull` is the handoff between them, so keep
CLAUDE.md/TODO.md up to date and pushed before switching machines — a fresh
Claude Code session on either host reads its project context from these
files plus `git log`, not from any state carried over from the other host.

**Client dev machine**: Lenovo ThinkPad 11e running Debian 13 + Openbox
(matches target hardware)
- **Editor**: VS Code via Remote SSH from Windows if preferred
- **Required packages** (install with `sudo apt install`):
  ```
  openbox obconf lightdm lightdm-gtk-greeter
  python3 python3-pip python3-pygame
  python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-xlib
  chromium git curl rsync xbindkeys x11-utils xdotool
  alsa-utils network-manager fonts-quicksand
  tuxpaint tuxtype tuxmath gcompris-qt cheese
  libreoffice-writer libreoffice-calc libreoffice-impress
  luanti luanti-game-minetest
  ```
  Second block (`tuxpaint` onward): curated-app binaries `server/seed_plugins.py` assumes are present. Seeding delivers plugin bundles (manifest+icon) only, not underlying programs. `gcompris-qt` (not `gcompris`), `luanti-game-minetest` are correct package names. `fonts-quicksand` for Quicksand font (see DESIGN-TOKENS.md). `alsa-utils`, `python3-xlib`, `rsync` were missing from dev image — see HARDWARE-NOTES.md.
- **X11 debugging tools**: `xprop` and `xwininfo` (in x11-utils) — verify EWMH struts and window states
- **Hardware-specific fixes** (see HARDWARE-NOTES.md for details):
  - Audio boots muted: `install.sh` runs `amixer sset Master 70% unmute`
  - ALSA underruns: partially mitigated with `pygame.mixer.pre_init(frequency=48000, ...)`, low-severity known issue
  - Chromium crash: `.config` chown fix in `install.sh`
  - Ctrl+Alt+F1-F12 VT switching: blocked via `Option "DontVTSwitch"` in `system/X11/xorg.conf.d/10-classpad-no-vtswitch.conf`
- **Unattended security updates:** `install.sh` installs `unattended-upgrades` package, writes `/etc/apt/apt.conf.d/20auto-upgrades` and `52classpad-auto-reboot`. `Unattended-Upgrade::Automatic-Reboot-WithUsers "true"` for kiosk always-logged-in scenario. Reboot time: 03:30.
- **`install.sh` auto-reboot:** Final step. `CLASSPAD_SKIP_REBOOT` to opt out.
- **`graphical.target`:** `install.sh` runs `systemctl set-default graphical.target` — minimal install defaults to `multi-user.target`.

**Server dev machine**: Windows, via WSL2 + Docker — decided 2026-07-30. Keep
the repo checkout on the native WSL2 filesystem (e.g. `~/classpad`), not
under `/mnt/c/...` — bind mounts from the Windows drive are noticeably
slower and SQLite (Phase 7) is sensitive to slow/networked filesystem I/O
for its locking. Target deployment is Ubuntu Server on Hyper-V on real
server hardware — x86_64, so no multi-arch build concerns; a Docker image
built in WSL2 (also x86_64) runs unmodified there.

---

## Network & Deployment Context

- School network: DHCP, WPA2-Enterprise, PEAP/MSCHAPv2 specifically (confirmed 2026-07-31 — corrected from the earlier generic "PEAP/TTLS"), Zscaler content filtering. `scripts/install.sh` (Phase 11) creates the NetworkManager profile via `nmcli` (`wifi-sec.key-mgmt wpa-eap`, `802-1x.eap peap`, `802-1x.phase2-auth mschapv2`) from `CLASSPAD_WIFI_SSID`/`CLASSPAD_WIFI_IDENTITY`/`CLASSPAD_WIFI_PASSWORD`/`CLASSPAD_WIFI_CA_CERT` env vars — never hardcoded, add-only (never modifies/deletes an existing connection). Actual PEAP association is **unverified** — no RADIUS server available in dev, see TODO.md Phase 11.
- Machine identity: hostname is `CPad<serialnumber>` (from `dmidecode -s system-serial-number`) and is the authoritative machine ID server-side (`machines.id`) — `launcher/config.py` (Phase 9) should use `socket.gethostname()` for the `/config/<machine_id>` and `/telemetry/<machine_id>` calls, matching this. `scripts/install.sh` sets the hostname once at install time (requires root; a later boot path might not have it) and also writes it to `/opt/classpad/machine_id` as a fallback record — see `pre-build-decisions.md` §7. Admins additionally give each machine a friendly `display_name` (e.g. `blue-3`) in the admin portal, shown in place of the hostname there and matched to a physical sticker on the machine (see "Central Server" above) — portal-only decoration; the hostname itself does not change and the client never sees or sends its own `display_name`.
- Central server: local network, Docker — deployment target is Ubuntu Server on Hyper-V, on real server hardware (decided 2026-07-30). Developed separately from the 11e client (see Development Environment above). **Server hostname: decided 2026-07-31 — hardcoded to `classpad-admin`** (`launcher/config.py`'s `DEFAULT_SERVER_URL = "http://classpad-admin:5000"`, port matching `server/docker-compose.yml`/`server/Dockerfile`'s `5000`). Each deployment site's own local DNS just needs an A record for that name — a fresh machine then needs zero configuration to find the server. `CLASSPAD_SERVER_URL` (env var, checked first) and `/opt/classpad/server_url` (file, checked second) both still override this, for testing or a site using a different naming convention.
- SMTP: unauthenticated relay inside WAN, accepts mail for @education.vic.gov.au and @edumail.vic.gov.au
- Target deployment: Lenovo ThinkPad 11e 3rd gen (20G9S05P00) and 5th gen (20LRS04R00)

**Server host bring-up** — see HARDWARE-NOTES.md for full details. Key points:
  - Verify `docker compose version` (may need install)
  - Add user to `docker` group: `sudo usermod -aG docker <user>`
  - Requires `server/.env` with `CLASSPAD_ADMIN_USERNAME`, `CLASSPAD_ADMIN_PASSWORD`, `CLASSPAD_SECRET_KEY`
  - Firewall: may need explicit allow for port 5000/tcp

**`server/quickstart.sh`** — wraps `.env` creation + `docker compose up --build -d`. Prompts for credentials if `.env` doesn't exist, generates `CLASSPAD_SECRET_KEY`, writes `server/.env` with `chmod 600`. Detects docker-group and compose-plugin issues.

**Server bug fixes** — see HARDWARE-NOTES.md for details: `pygame` added to `server/requirements.txt` (2026-08-05).
