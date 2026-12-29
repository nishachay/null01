# Null 01 — Design System (`v1.0`)

Minimal, calm, zero-slop hardware instrument UI built strictly on **`Geist Pixel`** + **`Geist Mono`** (100% bundled offline in `app/vendor/fonts/` — zero external CDN, zero fallback system fonts).

## 1. Typography (Strict Rule)
| Token | Font | Weights | Used For |
| :--- | :--- | :--- | :--- |
| `--font-pixel` | **`Geist Pixel Square`** | `400` | **`Null 01`** wordmark, hero gesture headlines (`Point to aim.`), modal titles, tap-ring word (`Ready` / `Tap!`) |
| `--font-mono` | **`Geist Mono`** | `400, 500, 600, 700` | Everything else: sublines, buttons, segmented toggles, labels, keycaps, inputs, telemetry, Test Lab, 3D Build Guide |

**Hard rule:** Never introduce `Inter`, `Arial`, `Roboto`, or `system-ui` anywhere in CSS, HTML, or GTK/Cairo UI.

## 2. Color Tokens (Preserved Calm Dark Palette)
- **Surfaces:** `--bg` `#0b0b0c` · `--surface` `#121214` · `--surface-raised` `#18181b` · `--surface-hover` `#1f1f23` · `--surface-sunk` `#0d0d0f`
- **Foregrounds (WCAG 2.2 AA ≥ 4.5:1):** `--fg` `#f5f5f7` · `--fg-soft` `#d1d1d6` · `--muted` `#93939a` · `--dim` `#82828a`
- **Signals:** `--green` `#30d158` (active/connected) · `--amber` `#f5b942` (scroll/warning) · `--red` `#ff453a` (recording/error) · `--blue` `#5ac8fa` (voice/info)
- **Borders:** hairline `1px` only — `--line-soft` (`6%`), `--line` (`10%`), `--line-strong` (`18%`), `--line-active` (`34%`).

## 3. Geometry & Component Anatomy
All radii follow **Geist Pixel's crisp square grid** with concentric nesting (`outer = inner + pad + border`):
- **`--r-xs` (`2px`):** square status LED pixel (`7×7`), slider track, wordmark `01` index badge
- **`--r-sm` (`4px`):** buttons, active toggle segments, keycaps, switch thumb, toast
- **`--r-md` (`6px`):** segmented docks (`LEFT/RIGHT`, `DEMO/LIVE`, `01..04` gesture bar), text inputs, voice box
- **`--r-lg` (`10px`):** modal sheets (`Calibrate`, `Settings`, `Shortcuts`)

### Signatures
- **Hardware Toggle Switch:** `40×22px`, `3px` radius track, **`14×14px` square thumb** (`#f5f5f7` off, `#30d158` on)
- **Fader Slider:** `2px` hairline track + **`12×18px` vertical rectangular fader knob** (not round Apple dot)
- **Gesture Bar (`01..04`):** indexed monospace labels (`01 POINT / AIM`, `02 TAP / CLICK`, `03 ROLL / SCROLL`, `04 LIFT / SPEAK`) with crisp hairline sliding thumb
- **Wordmark:** pure **`Null 01`** set in **`Geist Pixel`** paired with a single `7×7` square LED status dot
- **Kickers:** `// POINTER & RING`, `// DICTATION` (`Geist Mono` `10px`, uppercase, `0.10em` tracking)

## 4. Files
- Tokens & fonts: [`app/tokens.css`](../app/tokens.css) · `app/vendor/fonts/`
- Companion app: [`app/index.html`](../app/index.html) · [`app/app.css`](../app/app.css)
- Test Lab: [`app/test.html`](../app/test.html)
- 3D DIY Build Viewer: [`app/build3d.html`](../app/build3d.html)
- App icon: [`packaging/null01.svg`](../packaging/null01.svg)
- Mini HUD overlay: [`hud_overlay.py`](../hud_overlay.py)
