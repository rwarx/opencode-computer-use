"""Low-token screen digest regressions (synthetic PNG, mocked UIA/OCR, no desktop)."""
import io
from types import SimpleNamespace

from PIL import Image, ImageDraw

from opencode_computer_use import digest, server
from opencode_computer_use.coords import MonitorInfo


def _png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _white_png(width=100, height=80):
    return _png(Image.new("RGB", (width, height), "white"))


def _cap(png=None, width=None, height=None, scale=1.0, monitor=None,
         region=None, origin=(0, 0)):
    if png is None:
        png = _white_png(width or 100, height or 80)
    if width is None or height is None:
        with Image.open(io.BytesIO(png)) as img:
            width, height = img.size
    if monitor is not None:
        origin = (monitor.x, monitor.y)
    return SimpleNamespace(png=png, width=width, height=height, scale=scale,
                           monitor=monitor, region=region, origin=origin)


def _monitor(x=0, y=0, width=100, height=80, mid=0):
    return MonitorInfo(mid, "test", x, y, width, height, True, 1.0)


def _node(control_type, name, x, y, width, height, *, enabled=True, offscreen=False,
          children=None):
    return {"control_type": control_type, "name": name, "x": x, "y": y,
            "width": width, "height": height, "cx": x + width // 2,
            "cy": y + height // 2, "enabled": enabled, "offscreen": offscreen,
            "depth": 1, "children": children or []}


def _tree(*children, x=-100, y=-100, width=4000, height=4000):
    return {"tree": {
        "control_type": "Pane", "name": "", "x": x, "y": y,
        "width": width, "height": height, "cx": x, "cy": y,
        "enabled": True, "offscreen": False, "depth": 0,
        "children": list(children)}, "truncated": False}


def _ocr(text, x, y, width, height, confidence=0.9):
    return {"text": text, "x": x, "y": y, "width": width, "height": height,
            "confidence": confidence}


def _section(text, name):
    """Return the lines of the UI/TEXT section."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name} ("))
    out = []
    for line in lines[start + 1:]:
        if line.startswith(("UI (", "TEXT (", "NEXT:")):
            break
        out.append(line)
    return out


def _wire(monkeypatch, tree=None, blocks=None):
    calls = {"ui": [], "ocr": []}

    def load_tree(hwnd, depth, max_elements):
        calls["ui"].append((hwnd, depth, max_elements))
        if isinstance(tree, Exception):
            raise tree
        return tree if tree is not None else _tree()

    def load_ocr(png):
        calls["ocr"].append(png)
        if isinstance(blocks, Exception):
            raise blocks
        return list(blocks or [])

    monkeypatch.setattr(digest, "_load_ui_tree", load_tree)
    monkeypatch.setattr(digest, "_load_ocr", load_ocr)
    return calls


# ---------- geometry / coordinates ----------

def test_negative_origin_region_colors_and_ui_ocr_dedup(monkeypatch):
    img = Image.new("RGB", (60, 50), "white")
    draw = ImageDraw.Draw(img)
    # Region (10,10,60,50) on monitor (-100,50) -> viewport origin (-90,60).
    draw.rectangle([0, 0, 29, 19], fill="#2563EB")
    draw.rectangle([8, 6, 19, 11], fill="#FFFFFF")
    monitor = _monitor(x=-100, y=50, width=200, height=150)
    cap = _cap(_png(img), monitor=monitor, region=(10, 10, 60, 50))
    tree = _tree(
        _node("Button", "Save", -90, 60, 30, 20),          # inside viewport
        _node("Button", "Elsewhere", 200, 200, 20, 20),    # outside capture
    )
    blocks = [
        _ocr("Save", 2, 3, 20, 8, 0.98),                  # duplicates UIA button
        _ocr("Filename", 35, 10, 20, 8, 0.90),
    ]
    _wire(monkeypatch, tree, blocks)

    text = digest.build_digest(cap)

    assert text.startswith("SCREEN DIGEST mode=economy viewport=(-90,60,60,50) "
                           "image=60x50 scale=1.0000 monitor=0 monitor_origin=(-100,50) "
                           "region=(10,10,60,50) coords=virtual-desktop-px")
    assert "sources: ui=ok(1/1) ocr=ok(1/2,dedup=1) colors=ok" in text
    assert "quality=high warnings=0" in text
    assert "Elsewhere" not in text
    ui = _section(text, "UI")
    ocr = _section(text, "TEXT")
    assert ui == ['U1 Button "Save" x=-90 y=60 w=30 h=20 center=(-75,70) enabled '
                  'bg=#2563EB fg=#FFFFFF contrast=5.17']
    assert ocr == ['T1 x=-55 y=70 w=20 h=8 center=(-45,74) conf=0.90 '
                   '"Filename" bg=#FFFFFF']
    assert text.count('"Save"') == 1
    # Monitor-local region for escalation to the existing screenshot tool.
    assert "computer_screenshot(monitor=0, region={x:10,y:10,w:60,h:50})" in text


def test_scaled_capture_maps_image_px_to_virtual_px(monkeypatch):
    monitor = _monitor(x=-100, y=50, width=200, height=160)
    cap = _cap(_white_png(100, 80), scale=0.5, monitor=monitor)
    assert digest.capture_geometry(cap) == ((-100, 50, 200, 160), 0.5)
    tree = _tree(_node("Button", "Go", -60, 70, 40, 20))
    blocks = [_ocr("Hello", 10, 20, 20, 8, 0.9)]
    _wire(monkeypatch, tree, blocks)

    text = digest.build_digest(cap, include_colors=False)

    assert "viewport=(-100,50,200,160) image=100x80 scale=0.5000" in text
    assert 'T1 x=-80 y=90 w=40 h=16 center=(-60,98) conf=0.90 "Hello"' in text
    assert 'U1 Button "Go" x=-60 y=70 w=40 h=20 center=(-40,80) enabled' in text
    assert "colors=off" in text


def test_all_monitors_viewport_uses_virtual_origin(monkeypatch):
    cap = _cap(_white_png(320, 100), scale=1.0, monitor=None, origin=(-100, 0))
    assert digest.capture_geometry(cap) == ((-100, 0, 320, 100), 1.0)
    _wire(monkeypatch, _tree(), [_ocr("Taskbar", 5, 5, 30, 10)])
    text = digest.build_digest(cap, include_colors=False)
    assert "monitors=all origin=(-100,0) coords=virtual-desktop-px" in text
    assert "T1 x=-95 y=5 w=30 h=10" in text


def test_ui_and_ocr_clipped_to_viewport_with_unicode_and_quotes(monkeypatch):
    cap = _cap(_white_png(60, 40))
    tree = _tree(
        _node("Button", 'Say "Hi"\nnow', -20, 10, 40, 20),  # clipped left
        _node("Text", "Сохранить", 10, 20, 30, 10),
        _node("Button", "Gone", 100, 100, 20, 20),
    )
    blocks = [_ocr("  Готово\nк печати  ", 5, 5, 40, 10, 0.8)]
    _wire(monkeypatch, tree, blocks)
    text = digest.build_digest(cap, include_colors=False)
    assert 'U1 Button "Say \'Hi\' now" x=0 y=10 w=20 h=20 center=(0,20) enabled' in text
    assert 'Text "Сохранить"' in text
    assert "Gone" not in text
    assert '"Готово к печати"' in text
    assert "conf=0.80" in text


# ---------- dedup / priority / limits ----------

def test_dedup_nested_ui_and_ocr_blocks(monkeypatch):
    cap = _cap(_white_png())
    tree = _tree(
        _node("Text", "Save", 16, 14, 18, 10),   # nested inside the button
        _node("Button", "Save", 10, 10, 30, 20),
        _node("Button", "Cancel", 50, 10, 30, 20),
    )
    blocks = [
        _ocr("Save", 12, 12, 20, 8, 0.99),       # duplicate of UI button
        _ocr("Cancel", 52, 12, 20, 8, 0.95),     # duplicate of UI button
        _ocr("Cancel", 50, 60, 30, 10, 0.90),    # separate occurrence: keep
        _ocr("Hello", 10, 50, 30, 10, 0.80),     # duplicate OCR, lower conf
        _ocr("Hello", 10, 50, 30, 10, 0.93),     # duplicate OCR, higher conf
    ]
    _wire(monkeypatch, tree, blocks)

    text = digest.build_digest(cap, include_colors=False)

    assert "sources: ui=ok(2/2) ocr=ok(2/5,dedup=3) colors=off" in text
    ui = _section(text, "UI")
    assert len(ui) == 2
    assert ui[0].startswith('U1 Button "Save"')
    assert ui[1].startswith('U2 Button "Cancel"')
    ocr = _section(text, "TEXT")
    assert len(ocr) == 2
    assert '"Hello"' in ocr[0] and "conf=0.93" in ocr[0]
    assert '"Cancel"' in ocr[1] and "conf=0.90" in ocr[1]
    assert text.count('"Hello"') == 1


def test_limits_keep_interactive_ui_and_best_ocr(monkeypatch):
    cap = _cap(_white_png())
    tree = _tree(
        _node("Text", "Intro", 5, 1, 40, 10),
        _node("Button", "B1", 5, 20, 20, 10),
        _node("Button", "B2", 30, 20, 20, 10),
        _node("Button", "B3", 5, 40, 20, 10),
        _node("Button", "B4", 30, 40, 20, 10),
        _node("Button", "B5", 5, 60, 20, 10),
    )
    blocks = [
        _ocr("Low1", 10, 50, 15, 8, 0.70),
        _ocr("Keep1", 10, 10, 15, 8, 0.90),
        _ocr("Low2", 30, 50, 15, 8, 0.80),
        _ocr("Keep2", 30, 10, 15, 8, 0.95),
    ]
    _wire(monkeypatch, tree, blocks)

    text = digest.build_digest(cap, max_elements=3, max_text_blocks=2,
                               include_colors=False)

    assert "sources: ui=ok(3/6) ocr=ok(2/4)" in text
    assert "WARNING: ui_truncated: kept 3 of 6 UIA elements (max_elements=3)" in text
    assert "WARNING: ocr_truncated: kept 2 of 4 OCR blocks (max_text_blocks=2)" in text
    ui_names = [line.split('"')[1] for line in _section(text, "UI")]
    assert ui_names == ["B1", "B2", "B3"]
    ocr_text = _section(text, "TEXT")
    assert '"Keep1"' in ocr_text[0] and '"Keep2"' in ocr_text[1]
    assert "Low1" not in text and "Low2" not in text and "Intro" not in text
    assert "quality=medium" in text


def test_max_chars_budget_is_strict_and_reports_truncation(monkeypatch):
    cap = _cap(_white_png())
    children = [_node("Button", f"Button {i} " + "x" * 40, 0, i * 5, 40, 4)
                for i in range(60)]
    _wire(monkeypatch, _tree(*children), [])

    text = digest.build_digest(cap, max_elements=60, max_chars=600,
                               include_colors=False)

    assert len(text) <= 600
    assert "WARNING: max_chars_truncated:" in text
    assert "quality=medium" in text
    assert text.startswith("SCREEN DIGEST mode=economy")

    tiny = digest.build_digest(cap, max_elements=60, max_chars=10,
                               include_colors=False)
    assert len(tiny) <= digest.MIN_CHARS
    assert tiny.startswith("SCREEN DIGEST mode=economy")


# ---------- colors ----------

def test_border_color_disabled_state_and_color_opt_out(monkeypatch):
    img = Image.new("RGB", (60, 30), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 59, 29], outline="#808080")
    cap = _cap(_png(img))
    tree = _tree(_node("Button", "Outline", 0, 0, 60, 30, enabled=False))
    _wire(monkeypatch, tree, [])

    text = digest.build_digest(cap)
    line = _section(text, "UI")[0]
    assert line.endswith(' disabled bg=#FFFFFF fg=#808080 contrast=3.95 border=#808080')

    plain = digest.build_digest(cap, include_colors=False)
    assert "bg=" not in plain and "colors=off" in plain


def test_low_confidence_ocr_is_marked_and_dropped(monkeypatch):
    cap = _cap(_white_png())
    blocks = [_ocr("Maybe", 10, 10, 20, 8, 0.30),
              _ocr("Noise", 10, 30, 20, 8, 0.10),
              _ocr("Clear", 10, 50, 20, 8, 0.95),
              _ocr("AlsoClear", 40, 10, 20, 8, 0.91)]
    _wire(monkeypatch, _tree(), blocks)

    text = digest.build_digest(cap, include_colors=False)

    assert "sources: ui=ok(0/0) ocr=ok(3/3) colors=off" in text
    assert "WARNING: low_confidence_dropped: 1 OCR blocks below 0.15 confidence" in text
    assert "Noise" not in text
    maybe = next(line for line in _section(text, "TEXT") if '"Maybe"' in line)
    assert "conf=0.30 low_conf" in maybe
    # 1 of 3 blocks is low confidence -> not over the 30% warning threshold.
    assert "low_confidence_ocr" not in text


def test_mostly_low_confidence_ocr_downgrades_quality(monkeypatch):
    cap = _cap(_white_png())
    blocks = [_ocr("Maybe", 10, 10, 20, 8, 0.30),
              _ocr("Clear", 10, 50, 20, 8, 0.95)]
    _wire(monkeypatch, _tree(), blocks)

    text = digest.build_digest(cap, include_colors=False)

    assert "WARNING: low_confidence_ocr: 1 of 2 text blocks below 0.50 confidence" in text
    assert "quality=medium" in text


# ---------- graceful degradation ----------

def test_unavailable_uia_and_ocr_degrade_gracefully(monkeypatch):
    cap = _cap(_white_png())
    _wire(monkeypatch,
          RuntimeError("UI Automation unavailable: comtypes missing"),
          RuntimeError("OCR not installed. Run: pip install opencode-computer-use[ocr]"))

    text = digest.build_digest(cap)

    assert "sources: ui=unavailable ocr=unavailable colors=ok" in text
    assert "quality=degraded" in text
    assert "WARNING: uia_unavailable: UI Automation unavailable: comtypes missing" in text
    assert "WARNING: ocr_unavailable: OCR not installed." in text
    assert "UI (" not in text and "TEXT (" not in text
    assert "NEXT: text-only digest." in text


def test_unexpected_source_errors_are_reported_as_failed(monkeypatch):
    cap = _cap(_white_png())
    _wire(monkeypatch, ValueError("uia boom"), RuntimeError("ocr backend crashed"))
    text = digest.build_digest(cap, include_colors=False)
    assert "WARNING: uia_failed: uia boom" in text
    assert "WARNING: ocr_failed: ocr backend crashed" in text
    assert "sources: ui=unavailable ocr=unavailable colors=off" in text


def test_sources_can_be_disabled_and_empty_digest_is_low_quality(monkeypatch):
    cap = _cap(_white_png())
    calls = _wire(monkeypatch, _tree(), [_ocr("Some text", 10, 10, 20, 8)])

    off = digest.build_digest(cap, include_ui=False, include_ocr=False,
                              include_colors=False)
    assert "sources: ui=off ocr=off colors=off" in off
    assert "quality=degraded warnings=0" in off
    assert calls == {"ui": [], "ocr": []}
    assert "WARNING:" not in off

    _wire(monkeypatch, _tree(), [])
    empty = digest.build_digest(cap, include_colors=False)
    assert "quality=low" in empty
    assert "WARNING: low_signal: no UIA elements or OCR text in viewport" in empty
    assert "UI (0):" in empty and "TEXT (0):" in empty


def test_unreadable_image_only_disables_colors(monkeypatch):
    cap = _cap(b"not a png", width=10, height=10)
    _wire(monkeypatch, _tree(_node("Button", "Ok", 0, 0, 10, 10)), [])
    text = digest.build_digest(cap)
    assert "sources: ui=ok(1/1) ocr=ok(0/0) colors=unavailable" in text
    assert "WARNING: colors_failed:" in text
    assert 'U1 Button "Ok"' in text


def test_truncated_uia_tree_and_ocr_bad_blocks(monkeypatch):
    cap = _cap(_white_png())
    payload = _tree(_node("Button", "Ok", 0, 0, 20, 10))
    payload["truncated"] = True
    blocks = [
        "garbage",
        {"text": "", "x": 0, "y": 0, "width": 10, "height": 10, "confidence": 0.9},
        {"text": "BadRect", "x": float("nan"), "y": 0, "width": 10,
         "height": 10, "confidence": 0.9},
        {"text": "Negative", "x": 0, "y": 0, "width": -5, "height": 10,
         "confidence": 0.9},
        {"text": "Outside", "x": 500, "y": 500, "width": 10, "height": 10,
         "confidence": 0.9},
        {"text": "Fine", "x": 5, "y": 5, "width": 20, "height": 8,
         "confidence": 0.9},
    ]
    _wire(monkeypatch, payload, blocks)

    text = digest.build_digest(cap, include_colors=False)

    assert "WARNING: ui_tree_truncated:" in text
    assert "ocr=ok(1/1)" in text
    assert '"Fine"' in text and "garbage" not in text
    assert "Outside" not in text


# ---------- server tool wiring ----------

def test_digest_tool_uses_single_capture_region_and_hwnd(monkeypatch):
    monitor = _monitor(x=-100, y=50, width=200, height=150)
    calls = []

    def fake_capture(mon, **kwargs):
        calls.append((mon, kwargs))
        return _cap(_white_png(60, 50), monitor=monitor, region=(10, 10, 60, 50))

    _wire(monkeypatch, _tree(_node("Button", "OK", -80, 70, 30, 20)), [])
    monkeypatch.setattr(server, "_resolve_capture_monitor", lambda _m: ([monitor], False))
    monkeypatch.setattr(server._cap, "capture_monitor", fake_capture)

    text = server.computer_screen_digest(region={"x": 10, "y": 10, "w": 60, "h": 50},
                                         hwnd=0, include_colors=False)

    assert isinstance(text, str) and text.startswith("SCREEN DIGEST mode=economy")
    assert len(calls) == 1
    assert calls[0] == (monitor, {"scale": 1.0, "region": (10, 10, 60, 50)})
    assert "viewport=(-90,60,60,50)" in text
    assert 'U1 Button "OK" x=-80 y=70 w=30 h=20 center=(-65,80) enabled' in text
    assert "region={x:10,y:10,w:60,h:50}" in text

    calls.clear()
    server.computer_screen_digest(hwnd=123, include_colors=False)
    assert len(calls) == 1 and calls[0][1] == {"scale": 1.0, "region": None}


def test_digest_tool_forwards_hwnd_to_uia(monkeypatch):
    monitor = _monitor()
    captured_hwnd = []
    monkeypatch.setattr(server, "_resolve_capture_monitor", lambda _m: ([monitor], False))
    monkeypatch.setattr(server._cap, "capture_monitor",
                        lambda *_a, **_kw: _cap(_white_png(), monitor=monitor))

    def load_tree(hwnd, depth, max_elements):
        captured_hwnd.append(hwnd)
        return _tree()

    monkeypatch.setattr(digest, "_load_ui_tree", load_tree)
    monkeypatch.setattr(digest, "_load_ocr", lambda _png: [])

    server.computer_screen_digest(hwnd=77, include_colors=False)
    server.computer_screen_digest(hwnd="0", include_colors=False)
    assert captured_hwnd == [77, None]


def test_digest_tool_all_monitors_and_region_validation(monkeypatch):
    mons = [_monitor(x=-100, y=0, width=120, height=80, mid=0),
            _monitor(x=20, y=0, width=100, height=80, mid=1)]
    resolved = []

    def fake_resolve(monitor):
        resolved.append(monitor)
        return (mons, True)

    monkeypatch.setattr(server, "_resolve_capture_monitor", fake_resolve)

    def unexpected(*_a, **_kw):
        raise AssertionError("capture must not start when region is invalid")

    monkeypatch.setattr(server._cap, "capture_all", unexpected)
    monkeypatch.setattr(server._cap, "capture_monitor", unexpected)

    result = server.computer_screen_digest(region=[0, 0, 10, 10], monitor="all")
    assert result.startswith("ERROR (computer_screen_digest):")
    assert "region requires a single monitor" in result

    all_calls = []

    def fake_capture_all(m, **kwargs):
        all_calls.append((m, kwargs))
        return _cap(_white_png(320, 100), monitor=None, origin=(-100, 0))

    monkeypatch.setattr(server._cap, "capture_all", fake_capture_all)
    _wire(monkeypatch, _tree(), [])
    text = server.computer_screen_digest(monitor="all", include_colors=False)
    assert len(all_calls) == 1 and all_calls[0][0] == mons
    assert "viewport=(-100,0,320,100)" in text
    assert "monitors=all origin=(-100,0)" in text


def test_digest_tool_does_not_require_emergency_stop_reset(monkeypatch):
    """The digest is read-only and must stay usable while input is stopped."""
    from opencode_computer_use import safety

    monitor = _monitor()
    monkeypatch.setattr(server, "_resolve_capture_monitor", lambda _m: ([monitor], False))
    monkeypatch.setattr(server._cap, "capture_monitor",
                        lambda *_a, **_kw: _cap(_white_png(), monitor=monitor))
    _wire(monkeypatch, _tree(_node("Button", "OK", 0, 0, 20, 10)), [])
    safety.emergency_stop("test")
    try:
        text = server.computer_screen_digest(include_colors=False)
        assert "SCREEN DIGEST" in text
        assert '"OK"' in text
    finally:
        safety.reset_stop()
