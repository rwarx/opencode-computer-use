# Changelog

## Unreleased — new feature

- New read-only tool `computer_screen_digest` (economy / low-token mode, 37 tools
  total): one local capture turned into compact text — UIA controls (exact rects,
  enabled/disabled), OCR text blocks, Pillow dominant bg/fg/border colors and
  contrast — deduplicated, budgeted by `max_elements` / `max_text_blocks` /
  `max_chars`, with `sources`, `quality`, `warnings`, virtual-desktop px
  coordinates and an escalation hint to `computer_screenshot` for the same
  region. UIA/OCR stay optional and degrade with explicit warnings; existing
  tools and their defaults are unchanged.
- Docs: economy-mode section in README, tool count/architecture updated.
- Tests: `tests/test_screen_digest.py` (synthetic PNG, mocked UIA/OCR, no desktop).

## Unreleased — bug fixes

- Fix OCR text clicks with `monitor="all"` and screenshot coordinate guidance
  for regions and negative virtual-desktop origins.
- Correct annotated screenshot origins, output dimensions, and plain-image
  fallback when UI Automation is unavailable.
- Reject invalid capture scales, non-positive or out-of-monitor regions,
  and input coordinates outside available monitors.
- Cancel ongoing keyboard/mouse gestures on emergency stop, release input
  held by the server on stop or errors, and permit release commands while stopped.
- Fix pointer-sized WinAPI declarations for clipboard memory and window/process
  handles; validate clipboard failures before copying or pasting.
- Fix UIA Invoke interface casting, foreground-window defaults, and target
  validation, including single-monitor policy enforcement before invocation.
- Preserve horizontal scrolling in batch actions.
- Make protocol tests portable and desktop tests explicitly opt-in; keep
  manual Notepad files in unique temporary directories with process cleanup.
- Add mocked regression tests; no new MCP tools or capabilities.

## 0.1.2 — 2026-10-08

- New: `computer_screenshot_annotated` (set-of-marks) — numbered badges on
  clickable elements from UI Automation; agent says "click #7" with exact
  coords instead of guessing pixels (36 tools total)
- UIA garbage-rect filtering (virtualized/offscreen items) + per-monitor
  bounds so other screens don't eat the mark budget
- 34 automated pytest tests (added annotate mapping + annotated protocol test)

- Faster screenshots: bilinear downscale (was Lanczos), PNG `compress_level=3`
  (was 6), new `COMPUTER_USE_RESAMPLE` / `COMPUTER_USE_PNG_COMPRESS` knobs
- Fixed JPEG screenshots mislabeled as `image/png` (now `image/jpeg`)
- Fixed risky-text filter missing `format D:` (trailing `\b` bug, caught by tests)
- 29 automated pytest tests: coords, safety policy, keyboard mapping, live MCP
  protocol (PNG+JPEG magic bytes, overlay, e-stop, batch, safe-mode refusal)
- `tests/bench_shots.py` benchmark; fast-loop recipe `scale=0.5 + jpeg=true`
  (~30 ms / ~0.1 MB vs ~120 ms / ~2.1 MB default)

First public release. Verified live on Windows 10 (dual-monitor).

- 35 MCP tools (stdio): screenshot, 8× mouse, 5× keyboard, 6× window,
  3× OCR, 3× UI Automation, 4× wait/verify, batch, emergency stop, 2× overlay
- DPI-correct `CoordinateMapper` (100/125/150/200%, negative origins,
  per-monitor DPI) with unit tests
- Single-monitor lock mode (`COMPUTER_USE_SINGLE_MONITOR` + `COMPUTER_USE_MONITOR`)
- `screenshot_after` inline result images for the agent loop
- Unicode typing (Latin + Cyrillic verified byte-exact) + clipboard fallback
- UI Automation via comtypes (tree/find/invoke), RapidOCR fallback (optional deps)
- Safety: GUI-only (no shell), safe/autonomous modes, emergency stop kill-switch
- Click-through "OpenCode using your computer" banner in OpenCode dark theme,
  auto-show on input, auto-hide when idle
- Docs: README (EN/RU), ARCHITECTURE, RESEARCH, OpenCode config examples
- E2E verified: Notepad open→type→save→screenshot→close, Cyrillic roundtrip,
  cursor circles, overlay show/hide, single-monitor clamp
