"""Regression tests for server-side coordinate and capture helpers."""
from types import SimpleNamespace

import pytest

from opencode_computer_use import server
from opencode_computer_use.coords import MonitorInfo


def _monitor(x=0, y=0, width=100, height=80):
    return MonitorInfo(0, "test", x, y, width, height, True, 1.0)


def test_parse_region_rejects_non_positive_dimensions():
    for region in ([0, 0, 0, 10], [0, 0, 10, 0], [0, 0, -1, 10]):
        with pytest.raises(ValueError, match="positive"):
            server._parse_region(region, _monitor())


def test_parse_region_rejects_region_outside_monitor():
    with pytest.raises(ValueError, match="monitor bounds"):
        server._parse_region([90, 0, 20, 10], _monitor())


def test_parse_region_accepts_valid_region():
    assert server._parse_region([10, 20, 30, 40], _monitor()) == (10, 20, 30, 40)


def test_screenshot_text_includes_region_and_virtual_origin():
    cap = SimpleNamespace(width=50, height=40, scale=0.5,
                          monitor=_monitor(x=-100, y=20),
                          region=(10, 5, 100, 80), origin=(-100, 20))
    text = server._shot_text(cap)
    assert "origin=(-100,20)" in text
    assert "region=(10, 5, 100, 80)" in text
    assert "origin + region" in text


@pytest.mark.parametrize("tool,backend,method", [
    (server.computer_mouse_up, server._mouse, "button_up"),
    (server.computer_key_up, server._kbd, "key_up"),
])
def test_release_allowed_during_emergency_stop(monkeypatch, tool, backend, method):
    released = []
    monkeypatch.setattr(backend, method, lambda value: released.append(value))
    monkeypatch.setattr(server._safety, "check_input_allowed",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("EMERGENCY STOP")))
    tool("left" if method == "button_up" else "CTRL")
    assert released


def test_unlocked_point_outside_real_monitors_rejected(monkeypatch):
    monkeypatch.setenv("COMPUTER_USE_SINGLE_MONITOR", "0")
    monkeypatch.setattr(server, "list_monitors", lambda: [_monitor()])
    with pytest.raises(ValueError, match="outside"):
        server._clamp_to_policy(1000, 1000)


def test_batch_preserves_horizontal_scroll(monkeypatch):
    calls = []
    monkeypatch.setattr(server._safety, "check_input_allowed", lambda *_: None)
    monkeypatch.setattr(server._safety, "is_stopped", lambda: False)
    monkeypatch.setattr(server, "_clamp_to_policy", lambda x, y: (x, y, ""))
    monkeypatch.setattr(server._mouse, "scroll_at", lambda *a: calls.append(a))
    monkeypatch.setattr(server, "_maybe_shot", lambda *_: [])
    monkeypatch.setattr(server, "_active_ctx", lambda: "")
    monkeypatch.setattr(server, "_cursor_ctx", lambda: "")
    result = server.computer_batch([{"type": "scroll", "x": 1, "y": 2,
                                    "clicks": -3, "horizontal": True}], False)
    assert "BATCH OK" in result[0].text
    assert calls == [(1, 2, -3, True)]


def test_annotated_capture_falls_back_to_image(monkeypatch):
    from opencode_computer_use import annotate
    cap = SimpleNamespace(width=100, height=80, scale=1.0, monitor=_monitor(),
                          region=None, mime="image/png", b64=lambda: "aW1hZ2U=")
    monkeypatch.setattr(server, "_resolve_capture_monitor", lambda _: ([_monitor()], False))
    monkeypatch.setattr(server._cap, "capture_monitor", lambda *_a, **_kw: cap)
    def unavailable(*_a, **_kw):
        raise RuntimeError("UIA unavailable")
    monkeypatch.setattr(annotate, "collect_marks", unavailable)
    content = server.computer_screenshot_annotated()
    assert {item.type for item in content} == {"text", "image"}


def test_annotated_dimensions_match_actual_image(monkeypatch):
    import io
    from PIL import Image
    from opencode_computer_use import annotate
    buf = io.BytesIO()
    Image.new("RGB", (640, 360)).save(buf, "PNG")
    cap = SimpleNamespace(width=1920, height=1080, scale=0.5,
                          monitor=_monitor(), region=None)
    monkeypatch.setattr(server, "_resolve_capture_monitor", lambda _: ([_monitor()], False))
    monkeypatch.setattr(server._cap, "capture_monitor", lambda *_a, **_kw: cap)
    monkeypatch.setattr(annotate, "collect_marks", lambda *_a: [])
    monkeypatch.setattr(annotate, "annotate_capture", lambda *_a: (buf.getvalue(), 1/6, []))
    monkeypatch.setattr(server, "_active_ctx", lambda: "")
    content = server.computer_screenshot_annotated()
    assert "model 640x360" in content[0].text


def test_click_text_all_monitors_uses_full_scale(monkeypatch):
    from opencode_computer_use import ocr, mouse

    monitor = _monitor(x=-100, y=0)
    monkeypatch.setattr(server._safety, "check_input_allowed", lambda *_a: None)
    monkeypatch.setattr(server, "_resolve_capture_monitor", lambda _monitor: ([monitor], True))
    monkeypatch.setattr(server._cap, "capture_all",
                        lambda _mons, **kwargs: SimpleNamespace(png=b"", scale=1.0))
    monkeypatch.setattr(ocr, "find_text", lambda *_a, **_kw: {
        "text": "Target", "cx": 20, "cy": 30, "confidence": 0.99})
    clicked = []
    monkeypatch.setattr(mouse, "click_at", lambda x, y, button: clicked.append((x, y, button)))
    monkeypatch.setattr(server, "_clamp_to_policy", lambda x, y: (x, y, ""))
    monkeypatch.setattr(server, "_maybe_shot", lambda *_a, **_kw: [])
    monkeypatch.setattr(server, "_active_ctx", lambda: "")
    monkeypatch.setattr(server, "_cursor_ctx", lambda: "")

    result = server.computer_click_text("Target", monitor="all", screenshot_after=False)

    assert clicked == [(-80, 30, "left")]
    assert "Clicked text" in result[0].text
