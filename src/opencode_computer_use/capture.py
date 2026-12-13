"""Fast per-monitor screenshots via mss -> Pillow.

Supports: single monitor, all-monitors (stitched), region capture,
downscaling (scale<1) with coordinate-scale reporting so the model
can return coords in the space it actually saw.
"""
from __future__ import annotations

import base64
import io
import math

import mss
from PIL import Image

from .config import Settings, log
from .coords import MonitorInfo


class CaptureResult:
    def __init__(self, png: bytes, width: int, height: int, scale: float,
                 monitor: MonitorInfo | None, region=None, mime: str = "image/png"):
        self.png = png
        self.width = width
        self.height = height
        self.scale = scale  # out/native; model divides by scale via model_to_screenshot
        self.monitor = monitor
        self.region = region
        self.origin = ((monitor.x, monitor.y) if monitor is not None else (0, 0))
        self.mime = mime

    def b64(self) -> str:
        return base64.b64encode(self.png).decode("ascii")


_RESAMPLE = {"bilinear": Image.BILINEAR, "bicubic": Image.BICUBIC,
             "lanczos": Image.LANCZOS, "nearest": Image.NEAREST}


def _to_png(img: Image.Image, scale: float, max_width: int, jpeg: bool = False):
    if not math.isfinite(scale) or not 0 < scale <= 1:
        raise ValueError("scale must be finite and in (0, 1]")
    native_w, native_h = img.size
    target_w = min(native_w, max_width)
    eff_scale = target_w / native_w if native_w else 1.0
    if scale and 0 < scale < 1.0:
        # explicit scale requested: combine with max_width clamp
        s = min(scale, eff_scale)
    else:
        s = eff_scale
    if s < 1.0:
        filt = _RESAMPLE.get(Settings.resample(), Image.BILINEAR)
        img = img.resize((max(1, int(native_w * s)), max(1, int(native_h * s))), filt)
    buf = io.BytesIO()
    if jpeg:
        img.convert("RGB").save(buf, "JPEG", quality=Settings.jpeg_quality())
        return buf.getvalue(), s, img.size[0], img.size[1], "image/jpeg"
    img.save(buf, "PNG", compress_level=Settings.png_compress())
    log.debug(f"capture encoded png {img.size[0]}x{img.size[1]} scale={s:.3f}")
    return buf.getvalue(), s, img.size[0], img.size[1], "image/png"


def validate_region(region: tuple[int, int, int, int], monitor: MonitorInfo | None = None) -> None:
    """Validate a region in monitor-local pixels when a monitor is specified."""
    x, y, width, height = region
    if width <= 0 or height <= 0:
        raise ValueError("region width and height must be positive")
    if monitor is not None and (x < 0 or y < 0 or x + width > monitor.width or y + height > monitor.height):
        raise ValueError("region must be fully inside the selected monitor bounds")


def capture_monitor(monitor: MonitorInfo, scale: float = 1.0,
                    region: tuple[int, int, int, int] | None = None,
                    jpeg: bool = False) -> CaptureResult:
    """region = (x, y, w, h) in monitor-local coords."""
    if region is not None:
        validate_region(region, monitor)
    with mss.mss() as sct:
        if region is not None:
            rx, ry, rw, rh = region
            grab = {"left": monitor.x + rx, "top": monitor.y + ry,
                    "width": rw, "height": rh}
        else:
            grab = {"left": monitor.x, "top": monitor.y,
                    "width": monitor.width, "height": monitor.height}
        shot = sct.grab(grab)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    png, eff, w, h, mime = _to_png(img, scale, Settings.max_screenshot_width(), jpeg)
    return CaptureResult(png, w, h, eff, monitor, region, mime)


def capture_all(monitors: list[MonitorInfo], scale: float = 1.0,
                jpeg: bool = False) -> CaptureResult:
    """Stitch all monitors into one virtual-desktop image."""
    min_x = min(m.x for m in monitors)
    min_y = min(m.y for m in monitors)
    max_r = max(m.right for m in monitors)
    max_b = max(m.bottom for m in monitors)
    with mss.mss() as sct:
        shot = sct.grab({"left": min_x, "top": min_y,
                         "width": max_r - min_x, "height": max_b - min_y})
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    png, eff, w, h, mime = _to_png(img, scale, Settings.max_screenshot_width(), jpeg)
    result = CaptureResult(png, w, h, eff, None, None, mime)
    result.origin = (min_x, min_y)
    return result


def capture_window_rect(vrect: tuple[int, int, int, int], scale: float = 1.0) -> CaptureResult:
    x, y, w, h = vrect
    with mss.mss() as sct:
        shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    png, eff, ow, oh, mime = _to_png(img, scale, Settings.max_screenshot_width())
    result = CaptureResult(png, ow, oh, eff, None, None, mime)
    result.origin = (x, y)
    return result
