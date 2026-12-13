"""Synthetic capture regressions; no desktop is accessed."""
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from opencode_computer_use import annotate, capture


def test_annotation_uses_negative_virtual_desktop_origin():
    buf = io.BytesIO()
    Image.new("RGB", (200, 100)).save(buf, "PNG")
    cap = SimpleNamespace(png=buf.getvalue(), monitor=None, region=None,
                          origin=(-100, -50), scale=1.0)
    marks = [{"id": 1, "cx": -80, "cy": -20}]
    _, _, result = annotate.annotate_capture(cap, marks)
    assert (result[0]["mx"], result[0]["my"]) == (20, 30)


def test_invalid_region_fails_before_opening_capture(monkeypatch):
    from opencode_computer_use.coords import MonitorInfo
    monitor = MonitorInfo(0, "test", 0, 0, 100, 100, True, 1.0)
    def unexpected_capture():
        raise AssertionError("capture opened before validation")
    monkeypatch.setattr(capture.mss, "mss", unexpected_capture)
    with pytest.raises(ValueError, match="monitor bounds"):
        capture.capture_monitor(monitor, region=(90, 0, 20, 10))


@pytest.mark.parametrize("scale", [0, -0.5, float("nan"), float("inf"), 2.0])
def test_invalid_capture_scale_is_rejected(scale):
    with pytest.raises(ValueError, match="scale"):
        capture._to_png(Image.new("RGB", (20, 20)), scale, 1920)
