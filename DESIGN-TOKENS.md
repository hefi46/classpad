# Launcher Visual Design

**"Soft pastel & calm" redesign, 2026-08-03** — replaced the original generic white-card/stock-blue-accent look across the button grid, pager, and bar.

---

## Design Token Set

A shared token set (not a shared module) — `launcher/button.py`/`launcher/pager.py` are pygame RGB tuples, `bar/bar.py` is Cairo 0-1 floats + hex strings. Separate processes on separate rendering stacks, so each expresses the same named values in its own format.

### Palette

| Token | Hex | Usage |
|-------|-----|-------|
| **Ink** | `#4A4358` | Text/icons, warmer than pure black |
| **Paper** | `#FFFCF7` | Tile/bar surface, warmer than stark white |
| **Border** | `#C9BAC2` | Dusty mauve |
| **Sage** | `#7CA79C` | Accent — pager arrows/dots, active wifi bars, "good" battery |
| **Sage-soft** | `#DCEBE7` | Hover fill, label chip |
| **Alert red** | `#C0392B` | Genuine alerts (wifi disconnected, battery low) |

**Note on alert red:** Deliberately keeps a real, clearly-legible warm red rather than folding into the pastel palette. See the "one flat color for every lit bar" comment in `bar/bar.py`: a teacher once misread a colored wifi indicator as an error signal, and the fix was to stop using red for a *non-error* state, not to make red itself less alarming.

---

## Typography

### Primary Font: Quicksand
`fonts-quicksand` package (see Required Packages in CLAUDE.md)

Replaces `DejaVu Sans` for:
- Tile labels
- Pager dot numerals
- Bar's clock/activity label

**Rationale:** Rounder terminals read as more "calm"/kid-friendly than a technical UI font.

### Fallback: DejaVu Sans
Still used for:
- Plugin-manager/wordprocessor toolbar's hand-drawn icons (unrelated to this font swap)
- Unicode ranges Quicksand doesn't cover

See the "Hand-drawn (Cairo)" comment in `bar/bar.py`.

---

## Tile Signature

A "paper card resting on the pastel wash":

- **Surface:** Cream (Paper color)
- **Border:** Thin dusty-mauve (Border color)
- **Corner radius:** 26px generous radius
- **Shadow:** Soft unblurred offset shadow
  - Cheap: one extra translucent `pygame.draw.rect` per tile
  - Pre-rendered once per `Button` alongside icon/label, not redrawn every frame
- **Label chip:** Small sage-tinted chip behind each label

---

## Background Themes

The admin portal's background picker (`server/models.py`'s `BACKGROUND_THEMES`) is a curated set of 5 named pastels rather than a freeform `<input type="color">`:

| Theme | Hex |
|-------|-----|
| **Sky** (default) | `#DCEEF7` |
| **Mint** | `#D5EFE7` |
| **Blush** | `#F7E5E5` |
| **Butter** | `#FFF9E3` |
| **Lilac** | `#EDE7F6` |

**Rationale:** A raw color picker let an admin choose a background that clashed with or killed contrast against the fixed tile/accent palette. A small pre-approved set is guaranteed to work with it.

**Storage:** Still a plain hex string in `settings.background_color`. The `/config` JSON contract is unchanged — `background.color` is still just a hex string, the client has no idea themes exist. This is purely an admin-portal-side constraint, enforced in `admin.py`'s `set_background_color` route (form submits a theme *name*, server looks up the hex — never trusts a raw hex from the form).

**Default:** Sky (`#DCEEF7`), matching `launcher/config.py`'s `DEFAULT_BACKGROUND_COLOR` fallback.

---

## Page-flip Animation

`main.py` slides the outgoing/incoming page's tiles horizontally over `PAGE_TRANSITION_SECONDS` (0.22s) with a cubic ease-out, on both arrow clicks and page-dot jumps.

**Implementation:** Deliberately cheap — the tiles are already-rendered `Button` surfaces (icon/label/shadow baked in at construction), so a "transition" is just interpolating a blit x-offset over a handful of frames at the existing 30fps cap (`Button.draw(surface, offset=(dx, dy))`). No re-rendering of text or icons mid-flight.

**Input handling:** Ignored while a transition is in flight (`transition is not None` guard in the event loop) rather than queued. 220ms isn't worth the complexity of queuing a click against tiles that are about to move.

**Config updates:** A poller-driven grid rebuild (server config change, not a user page-flip) cancels any in-flight transition and snaps instead — see the comment at that call site.

---

## Bar Styling

### Background
Cream background (`.classpad-bar` CSS class + `BAR_WINDOW_CSS`), added via the same `Gtk.CssProvider` the clock/button CSS already used. Replaces default GTK theme grey.

### Icons
Hand-drawn icons (`draw_home_icon`/`draw_speaker_icon`/`draw_battery_icon`) recolored via the `ICON_COLOR`/`BATTERY_COLOR_*` constants only — the drawing functions themselves are untouched, since they already took `color` as a parameter defaulting to the module constant.

### Volume Slider
Trough/highlight/slider retinted to sage via CSS:
- `scale trough`
- `scale trough highlight`
- `scale slider`

(GTK3 node selectors)

---

## Hover-only Description Subtext

Added same day as the redesign (2026-08-03).

Each tile's `manifest.json` `description` renders as small (15px, not bold) muted-mauve subtext below the label — but only while `Button.hovered` is true (`launcher/button.py`'s `draw()`), matching the existing hover-fill behavior.

**Rationale:** Grid stays visually calm/uncluttered at rest, extra context only appears when someone's actually looking at that tile.

**Implementation:**
- Pre-rendered once per `Button` at construction (`description_lines`), not per-frame
- `draw()` just conditionally blits already-rendered line surfaces
- `_wrap_description()` greedily word-wraps into up to `DESC_MAX_LINES` (2) lines sized to fit the tile width
- Hard-truncates with an ellipsis (character-by-character, not word-by-word) if description doesn't fit in 2 lines
- Single unbreakable long token like a URL still degrades gracefully

**Layout:** Fits inside the existing `MAX_TILE_SIZE=260` tile without any grid/layout changes — there was already ~65px of unused vertical space below the label at that size.
