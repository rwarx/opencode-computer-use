"""Low-token screen digest: one capture -> compact text for the model.

Economy/delegation mode for vision: instead of returning a screenshot image,
collect a text view of the captured region from three local sources and
deduplicate them:

  - UI Automation (optional): exact control rects, names, enabled state.
  - OCR (optional): visible text blocks with confidence.
  - Pillow (always available): dominant background/foreground/border colors
    and WCAG contrast ratio for each kept element.

All coordinates are virtual-desktop pixels, so they can be passed straight to
the existing click/type tools without any scale conversion. The digest is
read-only and never sends input. When text is not enough (icons, charts,
layout), the caller can escalate to ``computer_screenshot`` with the region
reported in the header.
"""
from __future__ import annotations

import io
import math
import re
from collections import Counter

from PIL import Image

from .annotate import CLICKABLE

DIGEST_VERSION = 1

DEFAULT_MAX_ELEMENTS = 40
DEFAULT_MAX_TEXT_BLOCKS = 60
DEFAULT_MAX_CHARS = 6000

MAX_ELEMENTS_LIMIT = 200
MAX_TEXT_BLOCKS_LIMIT = 300
MIN_CHARS = 400
MAX_CHARS_LIMIT = 20000

UI_DEPTH = 8
UI_MAX_SCAN = 4000
UI_NAME_MAX = 64
OCR_TEXT_MAX = 160
ERROR_TEXT_MAX = 120

OCR_MIN_CONFIDENCE = 0.15
OCR_LOW_CONFIDENCE = 0.5

MAX_WARNINGS = 6
UI_TYPES = set(CLICKABLE) | {
    "Text", "DataItem", "StatusBar", "ToolTip", "HeaderItem", "TitleBar",
}
INTERACTIVE = set(CLICKABLE)


# ---------- lazy optional providers (monkeypatched in tests) ----------

def _load_ui_tree(hwnd, depth, max_elements):
    from . import uia
    return uia.ui_tree(hwnd, depth=depth, max_elements=max_elements)


def _load_ocr(png_bytes):
    from . import ocr
    return ocr.ocr_image(png_bytes)


# ---------- small helpers ----------

def _clean(text, limit):
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(value) > limit:
        value = value[:max(0, limit - 3)].rstrip() + "..."
    return value


def _quote(text):
    return '"' + text.replace('"', "'") + '"'


def _norm_key(text):
    # Unicode-aware: keeps Latin/Cyrillic/digits, drops spaces and punctuation.
    return re.sub(r"[\W_]+", "", str(text or "").casefold())


def _clamp_int(value, low, high, default):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _exc_warning(code, exc):
    message = _clean(exc, ERROR_TEXT_MAX) or type(exc).__name__
    lowered = message.casefold()
    kind = "unavailable" if (
        isinstance(exc, (ImportError, ModuleNotFoundError))
        or "unavailable" in lowered or "not installed" in lowered
    ) else "failed"
    return f"{code}_{kind}: {message}"


def _intersection(a, b):
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    x0, y0 = max(ax0, bx0), max(ay0, by0)
    x1, y1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    return max(0, x1 - x0), max(0, y1 - y0)


def _overlap_ratio(a, b):
    iw, ih = _intersection(a, b)
    if iw <= 0 or ih <= 0:
        return 0.0
    smaller = min(max(1, a[2] * a[3]), max(1, b[2] * b[3]))
    return (iw * ih) / smaller


def _center_in(point, rect):
    cx, cy = point
    x, y, w, h = rect
    return x <= cx <= x + w and y <= cy <= y + h


def _clip_rect(x, y, w, h, viewport):
    vx, vy, vw, vh = viewport
    x0, y0 = max(x, vx), max(y, vy)
    x1, y1 = min(x + w, vx + vw), min(y + h, vy + vh)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1 - x0, y1 - y0


# ---------- capture geometry ----------

def capture_geometry(cap):
    """Return ((origin_x, origin_y, width, height), scale) in virtual px.

    The viewport is the native (pre-downscale) virtual-desktop rectangle that
    the PNG covers. ``scale`` maps image pixels to native pixels
    (virtual = origin + round(image_px / scale)).
    """
    scale = float(getattr(cap, "scale", 1.0) or 1.0)
    if not math.isfinite(scale) or scale <= 0:
        scale = 1.0
    monitor = getattr(cap, "monitor", None)
    region = getattr(cap, "region", None)
    origin = getattr(cap, "origin", (0, 0)) or (0, 0)
    if monitor is not None:
        ox = int(monitor.x) + (int(region[0]) if region else 0)
        oy = int(monitor.y) + (int(region[1]) if region else 0)
    else:
        ox, oy = int(origin[0]), int(origin[1])
    image_w = int(getattr(cap, "width", 0) or 0)
    image_h = int(getattr(cap, "height", 0) or 0)
    if monitor is not None and region is not None:
        width, height = int(region[2]), int(region[3])
    elif monitor is not None:
        width, height = int(monitor.width), int(monitor.height)
    else:
        width = int(round(image_w / scale))
        height = int(round(image_h / scale))
    return (ox, oy, max(0, width), max(0, height)), scale


# ---------- UI Automation ----------

def _walk_ui(tree, viewport):
    candidates = []
    stack = [tree]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        children = node.get("children") or []
        if isinstance(children, list):
            stack.extend(reversed(children))
        ct = str(node.get("control_type") or "")
        if ct not in UI_TYPES:
            continue
        if node.get("offscreen", False):
            continue
        name = _clean(node.get("name") or "", UI_NAME_MAX)
        interactive = ct in INTERACTIVE
        if not interactive and not name:
            continue
        try:
            x = int(node["x"])
            y = int(node["y"])
            w = int(node["width"])
            h = int(node["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        clipped = _clip_rect(x, y, w, h, viewport)
        if clipped is None:
            continue
        cx = int(node.get("cx", clipped[0] + clipped[2] // 2))
        cy = int(node.get("cy", clipped[1] + clipped[3] // 2))
        cx = max(clipped[0], min(cx, clipped[0] + clipped[2] - 1))
        cy = max(clipped[1], min(cy, clipped[1] + clipped[3] - 1))
        candidates.append({
            "kind": "ui", "control_type": ct, "name": name,
            "x": clipped[0], "y": clipped[1],
            "width": clipped[2], "height": clipped[3],
            "cx": cx, "cy": cy,
            "enabled": bool(node.get("enabled", True)),
            "interactive": interactive,
            "key": _norm_key(name),
            "area": clipped[2] * clipped[3],
        })
    return candidates


def _dedupe_ui(candidates):
    """Drop nested duplicates (e.g. Text 'Save' inside Button 'Save')."""
    ordered = sorted(candidates, key=lambda e: (
        0 if e["interactive"] else 1,
        0 if e["name"] else 1,
        e["y"], e["x"], -e["area"],
    ))
    kept, dropped = [], 0
    for item in ordered:
        rect = (item["x"], item["y"], item["width"], item["height"])
        duplicate = False
        if item["key"]:
            for prior in kept:
                if prior["key"] != item["key"]:
                    continue
                prior_rect = (prior["x"], prior["y"], prior["width"], prior["height"])
                if _overlap_ratio(rect, prior_rect) >= 0.5:
                    duplicate = True
                    break
        if duplicate:
            dropped += 1
        else:
            kept.append(item)
    return kept, dropped


# ---------- OCR ----------

def _collect_ocr(png_bytes, viewport, scale):
    ox, oy, vw, vh = viewport
    raw = _load_ocr(png_bytes)
    blocks, low_dropped = [], 0
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        text = _clean(item.get("text") or "", OCR_TEXT_MAX)
        if not text:
            continue
        try:
            x = float(item["x"])
            y = float(item["y"])
            w = float(item["width"])
            h = float(item["height"])
            conf = float(item.get("confidence", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h)):
            continue
        if not math.isfinite(conf):
            conf = 0.0
        conf = max(0.0, min(1.0, conf))
        if w <= 0 or h <= 0:
            continue
        if conf < OCR_MIN_CONFIDENCE:
            low_dropped += 1
            continue
        # Image pixels -> virtual-desktop pixels.
        vx = ox + int(round(x / scale))
        vy = oy + int(round(y / scale))
        rw = max(1, int(round(w / scale)))
        rh = max(1, int(round(h / scale)))
        clipped = _clip_rect(vx, vy, rw, rh, (ox, oy, vw, vh))
        if clipped is None:
            continue
        cx = clipped[0] + clipped[2] // 2
        cy = clipped[1] + clipped[3] // 2
        blocks.append({
            "kind": "text", "text": text,
            "x": clipped[0], "y": clipped[1],
            "width": clipped[2], "height": clipped[3],
            "cx": cx, "cy": cy,
            "confidence": round(conf, 3),
            "low_conf": conf < OCR_LOW_CONFIDENCE,
            "key": _norm_key(text),
        })
    return blocks, low_dropped


def _ocr_matches_ui(block, ui_items):
    key = block["key"]
    if not key:
        return False
    rect = (block["x"], block["y"], block["width"], block["height"])
    for ui in ui_items:
        ukey = ui["key"]
        if not ukey:
            continue
        text_match = key == ukey or (
            min(len(key), len(ukey)) >= 3 and (key in ukey or ukey in key))
        if not text_match:
            continue
        ui_rect = (ui["x"], ui["y"], ui["width"], ui["height"])
        if (_overlap_ratio(rect, ui_rect) >= 0.4
                or _center_in((block["cx"], block["cy"]), ui_rect)
                or _center_in((ui["cx"], ui["cy"]), rect)):
            return True
    return False


def _dedupe_ocr(blocks, ui_items):
    """Drop OCR blocks already described by UIA or duplicated by better OCR."""
    ordered = sorted(blocks, key=lambda b: (-b["confidence"], b["y"], b["x"]))
    kept, dup_ui, dup_ocr = [], 0, 0
    for block in ordered:
        if _ocr_matches_ui(block, ui_items):
            dup_ui += 1
            continue
        rect = (block["x"], block["y"], block["width"], block["height"])
        duplicate = False
        if block["key"]:
            for prior in kept:
                if prior["key"] != block["key"]:
                    continue
                prior_rect = (prior["x"], prior["y"], prior["width"], prior["height"])
                if _overlap_ratio(rect, prior_rect) >= 0.5:
                    duplicate = True
                    break
        if duplicate:
            dup_ocr += 1
        else:
            kept.append(block)
    return kept, dup_ui, dup_ocr


# ---------- colors (Pillow only) ----------

def _hex(rgb):
    return "#%02X%02X%02X" % (int(rgb[0]), int(rgb[1]), int(rgb[2]))


def _luminance(rgb):
    channels = []
    for value in rgb[:3]:
        c = value / 255.0
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(rgb_a, rgb_b):
    la, lb = _luminance(rgb_a), _luminance(rgb_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _sample_colors(img, box, want_border):
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    if width < 2 or height < 2:
        return {}
    crop = img.crop(box)
    if width * height > 4096:
        factor = min(64.0 / width, 64.0 / height)
        sample = crop.resize((max(2, int(width * factor)),
                              max(2, int(height * factor))), Image.NEAREST)
    else:
        sample = crop
    counts = Counter(sample.getdata())
    top = counts.most_common(8)
    if not top:
        return {}
    bg, bg_count = top[0]
    result = {"bg": _hex(bg)}
    # Foreground: highest-contrast color among the common colors.
    best_fg, best_contrast = None, 1.0
    for color, _count in top:
        ratio = contrast_ratio(color, bg)
        if ratio > best_contrast + 1e-9:
            best_fg, best_contrast = color, ratio
    if best_fg is not None and best_contrast >= 1.5:
        result["fg"] = _hex(best_fg)
        result["contrast"] = best_contrast
    if want_border:
        pixels = crop.load()
        perimeter = []
        for px in range(width):
            perimeter.append(pixels[px, 0])
            perimeter.append(pixels[px, height - 1])
        for py in range(1, height - 1):
            perimeter.append(pixels[0, py])
            perimeter.append(pixels[width - 1, py])
        if perimeter:
            border = Counter(perimeter).most_common(1)[0][0]
            if border != bg:
                result["border"] = _hex(border)
    return result


def _attach_colors(img, items, viewport, scale):
    ox, oy, _vw, _vh = viewport
    img_w, img_h = img.size
    cache = {}
    for item in items:
        ix0 = int(round((item["x"] - ox) * scale))
        iy0 = int(round((item["y"] - oy) * scale))
        ix1 = int(round((item["x"] + item["width"] - ox) * scale))
        iy1 = int(round((item["y"] + item["height"] - oy) * scale))
        ix0, iy0 = max(0, ix0), max(0, iy0)
        ix1, iy1 = min(img_w, ix1), min(img_h, iy1)
        if ix1 - ix0 < 2 or iy1 - iy0 < 2:
            continue
        box = (ix0, iy0, ix1, iy1)
        key = (box, item["kind"] == "ui")
        if key not in cache:
            try:
                cache[key] = _sample_colors(img, box, want_border=item["kind"] == "ui")
            except Exception:  # noqa: BLE001 - colors are supplementary
                cache[key] = {}
        if cache[key]:
            item["colors"] = cache[key]


def _color_suffix(item):
    colors = item.get("colors")
    if not colors:
        return ""
    parts = []
    if "bg" in colors:
        parts.append(f"bg={colors['bg']}")
    if "fg" in colors:
        parts.append(f"fg={colors['fg']}")
        parts.append(f"contrast={colors['contrast']:.2f}")
    if "border" in colors:
        parts.append(f"border={colors['border']}")
    return (" " + " ".join(parts)) if parts else ""


# ---------- formatting ----------

def _ui_line(index, item):
    state = "enabled" if item["enabled"] else "disabled"
    return (f"U{index} {item['control_type']} {_quote(item['name'])} "
            f"x={item['x']} y={item['y']} w={item['width']} h={item['height']} "
            f"center=({item['cx']},{item['cy']}) {state}{_color_suffix(item)}")


def _text_line(index, item):
    low = " low_conf" if item["low_conf"] else ""
    return (f"T{index} x={item['x']} y={item['y']} w={item['width']} "
            f"h={item['height']} center=({item['cx']},{item['cy']}) "
            f"conf={item['confidence']:.2f}{low} {_quote(item['text'])}"
            f"{_color_suffix(item)}")


def _capture_label(cap):
    monitor = getattr(cap, "monitor", None)
    region = getattr(cap, "region", None)
    origin = getattr(cap, "origin", (0, 0)) or (0, 0)
    if monitor is not None:
        label = f"monitor={monitor.id} monitor_origin=({monitor.x},{monitor.y})"
        if region:
            label += f" region=({int(region[0])},{int(region[1])},{int(region[2])},{int(region[3])})"
        return label
    return f"monitors=all origin=({int(origin[0])},{int(origin[1])})"


def _screenshot_hint(cap, viewport):
    vx, vy, vw, vh = viewport
    monitor = getattr(cap, "monitor", None)
    if monitor is not None:
        rx, ry = vx - int(monitor.x), vy - int(monitor.y)
        return (f"NEXT: text-only digest. For visual detail or unclear items call "
                f"computer_screenshot(monitor={monitor.id}, "
                f"region={{x:{rx},y:{ry},w:{vw},h:{vh}}}).")
    return ("NEXT: text-only digest. For visual detail or unclear items call "
            "computer_screenshot(monitor=<id>, region={x,y,w,h}) for the "
            "relevant monitor using monitor-local pixels.")


def _quality(ui_state, ocr_state, ui_kept, ocr_kept, ui_truncated, ocr_truncated,
             low_conf, text_kept, char_truncated):
    working = [state for state in (ui_state, ocr_state) if state == "ok"]
    if not working:
        return "degraded"
    if ui_kept + ocr_kept == 0:
        return "low"
    quality = "high" if len(working) == 2 else "medium"
    medium_triggers = (
        ui_truncated or ocr_truncated or char_truncated
        or (text_kept > 0 and low_conf / text_kept >= 0.5)
    )
    if medium_triggers:
        quality = "medium"
    return quality


def build_digest(cap, *, hwnd=None, include_ui=True, include_ocr=True,
                 include_colors=True, max_elements=DEFAULT_MAX_ELEMENTS,
                 max_text_blocks=DEFAULT_MAX_TEXT_BLOCKS,
                 max_chars=DEFAULT_MAX_CHARS) -> str:
    """Build the compact text digest for one already-captured screen frame."""
    viewport, scale = capture_geometry(cap)
    vx, vy, vw, vh = viewport
    max_elements = _clamp_int(max_elements, 1, MAX_ELEMENTS_LIMIT, DEFAULT_MAX_ELEMENTS)
    max_text_blocks = _clamp_int(max_text_blocks, 1, MAX_TEXT_BLOCKS_LIMIT,
                                 DEFAULT_MAX_TEXT_BLOCKS)
    max_chars = _clamp_int(max_chars, MIN_CHARS, MAX_CHARS_LIMIT, DEFAULT_MAX_CHARS)

    warnings = []

    # --- UIA ---
    ui_state = "off"
    ui_items_all, ui_dropped = [], 0
    ui_tree_truncated = False
    if include_ui:
        try:
            result = _load_ui_tree(hwnd, UI_DEPTH, UI_MAX_SCAN)
            tree = result.get("tree") if isinstance(result, dict) else result
            ui_tree_truncated = bool(result.get("truncated")) if isinstance(result, dict) else False
            candidates = _walk_ui(tree, viewport) if tree else []
            ui_items_all, ui_dropped = _dedupe_ui(candidates)
            ui_state = "ok"
            if ui_tree_truncated:
                warnings.append("ui_tree_truncated: UIA traversal hit depth/element limit")
        except Exception as exc:  # noqa: BLE001
            ui_state = "error"
            warnings.append(_exc_warning("uia", exc))

    # --- OCR ---
    ocr_state = "off"
    ocr_items_all, ocr_dropped, ocr_dupes = [], 0, 0
    try:
        png_bytes = cap.png
    except AttributeError:
        png_bytes = b""
    if include_ocr:
        try:
            raw_blocks, ocr_dropped = _collect_ocr(png_bytes, viewport, scale)
            ocr_items_all, dup_ui, dup_ocr = _dedupe_ocr(raw_blocks, ui_items_all)
            ocr_dupes = dup_ui + dup_ocr
            ocr_state = "ok"
            if ocr_dropped:
                warnings.append(
                    f"low_confidence_dropped: {ocr_dropped} OCR blocks below "
                    f"{OCR_MIN_CONFIDENCE:.2f} confidence")
        except Exception as exc:  # noqa: BLE001
            ocr_state = "error"
            warnings.append(_exc_warning("ocr", exc))

    # --- limits (keep the most useful items first, display in reading order) ---
    ui_truncated = len(ui_items_all) > max_elements
    if ui_truncated:
        warnings.append(
            f"ui_truncated: kept {max_elements} of {len(ui_items_all)} UIA elements "
            f"(max_elements={max_elements})")
    ui_items = ui_items_all[:max_elements]
    ui_items.sort(key=lambda e: (e["y"], e["x"]))

    ocr_truncated = len(ocr_items_all) > max_text_blocks
    if ocr_truncated:
        warnings.append(
            f"ocr_truncated: kept {max_text_blocks} of {len(ocr_items_all)} OCR blocks "
            f"(max_text_blocks={max_text_blocks})")
    ocr_items = ocr_items_all[:max_text_blocks]
    # _dedupe_ocr already ordered by confidence; higher confidence wins the budget.
    ocr_items.sort(key=lambda e: (e["y"], e["x"]))

    # --- colors ---
    colors_state = "off"
    if include_colors:
        try:
            with Image.open(io.BytesIO(png_bytes)) as raw_img:
                img = raw_img.convert("RGB")
            _attach_colors(img, ui_items, viewport, scale)
            _attach_colors(img, ocr_items, viewport, scale)
            colors_state = "ok"
        except Exception as exc:  # noqa: BLE001
            colors_state = "error"
            warnings.append(_exc_warning("colors", exc))

    low_conf = sum(1 for item in ocr_items if item["low_conf"])
    if ocr_state == "ok" and ocr_items and low_conf / len(ocr_items) >= 0.5:
        warnings.append(
            f"low_confidence_ocr: {low_conf} of {len(ocr_items)} text blocks below "
            f"{OCR_LOW_CONFIDENCE:.2f} confidence")
    if ui_state == "ok" and ocr_state == "ok" and not ui_items and not ocr_items:
        warnings.append("low_signal: no UIA elements or OCR text in viewport")

    # --- body lines ---
    body = []
    if ui_state == "ok":
        body.append(f"UI ({len(ui_items)}):")
        body.extend(_ui_line(i + 1, item) for i, item in enumerate(ui_items))
        if not ui_items:
            body.append("-")
    if ocr_state == "ok":
        body.append(f"TEXT ({len(ocr_items)}):")
        body.extend(_text_line(i + 1, item) for i, item in enumerate(ocr_items))
        if not ocr_items:
            body.append("-")

    # --- header ---
    def _state_label(state):
        if state == "ok":
            return "ok"
        if state == "error":
            return "unavailable"
        return "off"

    ui_source = f"ui={_state_label(ui_state)}"
    if ui_state == "ok":
        ui_source += f"({len(ui_items)}/{len(ui_items_all)})"
    ocr_source = f"ocr={_state_label(ocr_state)}"
    if ocr_state == "ok":
        ocr_details = f"{len(ocr_items)}/{len(ocr_items_all) + ocr_dupes}"
        if ocr_dupes:
            ocr_details += f",dedup={ocr_dupes}"
        ocr_source += f"({ocr_details})"
    colors_source = f"colors={_state_label(colors_state)}"
    title = (f"SCREEN DIGEST mode=economy viewport=({vx},{vy},{vw},{vh}) "
             f"image={int(getattr(cap, 'width', 0))}x{int(getattr(cap, 'height', 0))} "
             f"scale={scale:.4f} {_capture_label(cap)} coords=virtual-desktop-px")
    sources_line = f"sources: {ui_source} {ocr_source} {colors_source}"
    footer = _screenshot_hint(cap, viewport)

    def _header_lines(quality, chars_omitted):
        all_warnings = list(warnings)
        if chars_omitted:
            all_warnings.append(
                f"max_chars_truncated: {chars_omitted} lines omitted "
                f"(raise max_chars or narrow region)")
        lines = [title, sources_line, f"quality={quality} warnings={len(all_warnings)}"]
        for warning in all_warnings[:MAX_WARNINGS]:
            lines.append(f"WARNING: {warning}")
        if len(all_warnings) > MAX_WARNINGS:
            lines.append(f"WARNING: +{len(all_warnings) - MAX_WARNINGS} more")
        return lines

    def _fit(header, foot, char_budget):
        """Keep longest body prefix that fits; returns (kept_lines, omitted)."""
        fixed = header + foot
        used = len("\n".join(fixed))
        if used > char_budget:
            return [], len(body)
        kept = []
        for line in body:
            if used + 1 + len(line) > char_budget:
                break
            kept.append(line)
            used += 1 + len(line)
        return kept, len(body) - len(kept)

    omitted = 0
    quality = "degraded"
    final_lines = None
    for _ in range(5):
        quality = _quality(
            ui_state, ocr_state, len(ui_items), len(ocr_items),
            ui_truncated, ocr_truncated, low_conf, len(ocr_items), omitted > 0)
        header = _header_lines(quality, omitted)
        # Make sure fixed lines alone fit; drop footer, then warnings, if needed.
        foot = [footer]
        while len("\n".join(header + foot)) > max_chars:
            if foot:
                foot = []
            elif len(header) > 3:
                header.pop()
            else:
                break
        fixed_text = "\n".join(header + foot)
        if len(fixed_text) > max_chars:
            # Pathological tiny budget / huge header: keep only what fits.
            return fixed_text[:max_chars]
        kept_body, new_omitted = _fit(header, foot, max_chars)
        if new_omitted == omitted:
            final_lines = header + kept_body + foot
            break
        omitted = new_omitted
    if final_lines is None:
        quality = _quality(
            ui_state, ocr_state, len(ui_items), len(ocr_items),
            ui_truncated, ocr_truncated, low_conf, len(ocr_items), omitted > 0)
        header = _header_lines(quality, omitted)
        foot = [footer] if len("\n".join(header + [footer])) <= max_chars else []
        kept_body, _ = _fit(header, foot, max_chars)
        final_lines = header + kept_body + foot
    return "\n".join(final_lines)[:max_chars]
