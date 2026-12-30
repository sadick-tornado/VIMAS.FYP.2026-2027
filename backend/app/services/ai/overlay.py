"""Professional unified detection bounding-box & telemetry HUD renderer for VIMAS.

Used across:
- Live camera monitoring MJPEG streams, snapshots, and clips (`MonitoringService`)
- Offline multi-model video analysis annotated MP4s (`VideoAnalysisEngine`)
- Phase 5F video validation previews (`scripts/ai/validate_fire_smoke_videos.py`)

Designed for crisp commercial-grade legibility across bright daylight, indoor,
and low-light scenes while keeping per-frame CPU overhead minimal via ROI-scoped
NumPy/OpenCV alpha blending (no full-frame copies per box).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np


@dataclass(frozen=True)
class DetectionBoxStyle:
    category: str
    accent_bgr: tuple[int, int, int]
    glow_bgr: tuple[int, int, int]
    text_bgr: tuple[int, int, int]
    display_label: str
    fill_alpha: float
    is_hazard: bool = False


_PERSON_CLASSES = frozenset({"person", "pedestrian", "human", "worker", "people"})
_FIRE_CLASSES = frozenset({"fire", "flame", "flames", "wildfire"})
_SMOKE_CLASSES = frozenset({"smoke", "plume"})
_VEHICLE_CLASSES = frozenset(
    {
        "car",
        "truck",
        "bus",
        "motorcycle",
        "motorbike",
        "bicycle",
        "bike",
        "train",
        "boat",
        "airplane",
        "aeroplane",
        "forklift",
        "vehicle",
        "van",
        "suv",
    }
)
_BAG_CLASSES = frozenset(
    {"backpack", "handbag", "suitcase", "umbrella", "bag", "luggage"}
)
_ANIMAL_CLASSES = frozenset(
    {
        "dog",
        "cat",
        "bird",
        "horse",
        "sheep",
        "cow",
        "elephant",
        "bear",
        "zebra",
        "giraffe",
    }
)

# Signature VIMAS Pro semantic palette (BGR order for OpenCV)
COLOR_FIRE_BGR: tuple[int, int, int] = (58, 69, 255)      # #FF453A Vivid Crimson
COLOR_FIRE_GLOW: tuple[int, int, int] = (64, 140, 255)    # Warm Ember Highlight
COLOR_SMOKE_BGR: tuple[int, int, int] = (11, 158, 245)    # #F59E0B Radiant Amber
COLOR_SMOKE_GLOW: tuple[int, int, int] = (96, 206, 255)   # Soft Warm Amber
COLOR_PERSON_BGR: tuple[int, int, int] = (129, 185, 16)   # #10B981 Crisp Emerald
COLOR_PERSON_GLOW: tuple[int, int, int] = (190, 238, 120) # Soft Mint Highlight
COLOR_VEHICLE_BGR: tuple[int, int, int] = (233, 165, 14)  # #0EA5E9 Electric Sky Blue
COLOR_VEHICLE_GLOW: tuple[int, int, int] = (250, 212, 108)
COLOR_BAG_BGR: tuple[int, int, int] = (246, 92, 139)      # #8B5CF6 Royal Violet
COLOR_BAG_GLOW: tuple[int, int, int] = (252, 168, 198)
COLOR_ANIMAL_BGR: tuple[int, int, int] = (166, 184, 20)   # #14B8A6 Luminous Teal
COLOR_ANIMAL_GLOW: tuple[int, int, int] = (206, 226, 112)
COLOR_GENERAL_BGR: tuple[int, int, int] = (241, 102, 99)  # #6366F1 Modern Indigo
COLOR_GENERAL_GLOW: tuple[int, int, int] = (248, 168, 166)

COLOR_GLASS_BG: tuple[int, int, int] = (28, 18, 11)       # #0B121C Deep Obsidian Glass
COLOR_SHADOW_DARK: tuple[int, int, int] = (18, 12, 8)
COLOR_TEXT_LIGHT: tuple[int, int, int] = (250, 248, 245)
COLOR_TEXT_MUTED: tuple[int, int, int] = (212, 198, 184)
COLOR_PLATE_BGR: tuple[int, int, int] = (46, 204, 250)     # #FACC2E Amber-Gold Plate Focus
COLOR_PLATE_GLOW: tuple[int, int, int] = (140, 238, 255)   # Crisp Light Gold Highlight


def resolve_detection_style(
    class_name: str,
    model_role: str | None = None,
) -> DetectionBoxStyle:
    """Resolve semantic color, glow, fill alpha, and label for a detection class."""
    raw = str(class_name or "Object").strip() or "Object"
    lowered = raw.lower()

    if lowered in _FIRE_CLASSES:
        return DetectionBoxStyle(
            category="fire",
            accent_bgr=COLOR_FIRE_BGR,
            glow_bgr=COLOR_FIRE_GLOW,
            text_bgr=(255, 255, 255),
            display_label="FIRE",
            fill_alpha=0.16,
            is_hazard=True,
        )
    if lowered in _SMOKE_CLASSES:
        return DetectionBoxStyle(
            category="smoke",
            accent_bgr=COLOR_SMOKE_BGR,
            glow_bgr=COLOR_SMOKE_GLOW,
            text_bgr=(15, 22, 32),
            display_label="SMOKE",
            fill_alpha=0.15,
            is_hazard=True,
        )
    if model_role == "fire_smoke":
        return DetectionBoxStyle(
            category="fire",
            accent_bgr=COLOR_FIRE_BGR,
            glow_bgr=COLOR_FIRE_GLOW,
            text_bgr=(255, 255, 255),
            display_label=raw.upper(),
            fill_alpha=0.15,
            is_hazard=True,
        )
    if lowered in _PERSON_CLASSES:
        return DetectionBoxStyle(
            category="person",
            accent_bgr=COLOR_PERSON_BGR,
            glow_bgr=COLOR_PERSON_GLOW,
            text_bgr=(15, 25, 20),
            display_label=raw,
            fill_alpha=0.10,
        )
    if lowered in _VEHICLE_CLASSES:
        return DetectionBoxStyle(
            category="vehicle",
            accent_bgr=COLOR_VEHICLE_BGR,
            glow_bgr=COLOR_VEHICLE_GLOW,
            text_bgr=(255, 255, 255),
            display_label=raw,
            fill_alpha=0.11,
        )
    if lowered in _BAG_CLASSES:
        return DetectionBoxStyle(
            category="bag",
            accent_bgr=COLOR_BAG_BGR,
            glow_bgr=COLOR_BAG_GLOW,
            text_bgr=(255, 255, 255),
            display_label=raw,
            fill_alpha=0.11,
        )
    if lowered in _ANIMAL_CLASSES:
        return DetectionBoxStyle(
            category="animal",
            accent_bgr=COLOR_ANIMAL_BGR,
            glow_bgr=COLOR_ANIMAL_GLOW,
            text_bgr=(15, 25, 20),
            display_label=raw,
            fill_alpha=0.10,
        )
    return DetectionBoxStyle(
        category="general",
        accent_bgr=COLOR_GENERAL_BGR,
        glow_bgr=COLOR_GENERAL_GLOW,
        text_bgr=(255, 255, 255),
        display_label=raw,
        fill_alpha=0.09,
    )


def _blend_rect_roi(
    canvas: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    color_bgr: tuple[int, int, int],
    alpha: float,
) -> None:
    """Fast ROI-localized translucent rectangle fill (zero full-frame copy)."""
    h, w = canvas.shape[:2]
    rx1 = max(0, min(w, x1))
    ry1 = max(0, min(h, y1))
    rx2 = max(0, min(w, x2))
    ry2 = max(0, min(h, y2))
    if rx2 <= rx1 or ry2 <= ry1 or alpha <= 0.0:
        return
    roi = canvas[ry1:ry2, rx1:rx2]
    fill = np.empty_like(roi)
    fill[:] = color_bgr
    cv2.addWeighted(fill, alpha, roi, 1.0 - alpha, 0.0, dst=roi)


def _draw_rounded_rect_roi(
    canvas: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    color_bgr: tuple[int, int, int],
    alpha: float,
    radius: int = 6,
    border_bgr: tuple[int, int, int] | None = None,
    border_alpha: float = 0.65,
) -> None:
    """Draw a smooth anti-aliased rounded glass rectangle onto ROI slice."""
    h, w = canvas.shape[:2]
    rx1 = max(0, min(w - 1, x1))
    ry1 = max(0, min(h - 1, y1))
    rx2 = max(rx1 + 2, min(w, x2))
    ry2 = max(ry1 + 2, min(h, y2))
    rw = rx2 - rx1
    rh = ry2 - ry1
    if rw < 3 or rh < 3:
        return

    r = max(1, min(radius, rw // 2, rh // 2))
    mask = np.zeros((rh, rw), dtype=np.uint8)
    cv2.rectangle(mask, (r, 0), (rw - r - 1, rh - 1), 255, -1)
    cv2.rectangle(mask, (0, r), (rw - 1, rh - r - 1), 255, -1)
    cv2.circle(mask, (r, r), r, 255, -1, cv2.LINE_AA)
    cv2.circle(mask, (rw - r - 1, r), r, 255, -1, cv2.LINE_AA)
    cv2.circle(mask, (r, rh - r - 1), r, 255, -1, cv2.LINE_AA)
    cv2.circle(mask, (rw - r - 1, rh - r - 1), r, 255, -1, cv2.LINE_AA)

    roi = canvas[ry1:ry2, rx1:rx2]
    m_f = (mask.astype(np.float32) / 255.0) * float(alpha)
    m_3 = m_f[:, :, None]
    col_arr = np.array(color_bgr, dtype=np.float32).reshape(1, 1, 3)
    blended = roi.astype(np.float32) * (1.0 - m_3) + col_arr * m_3
    roi[:] = np.clip(blended, 0, 255).astype(np.uint8)

    if border_bgr is not None:
        # Subtle crisp perimeter outline around rounded box
        b_roi = roi.copy()
        # Top, bottom, left, right straight edges
        cv2.line(b_roi, (r, 0), (rw - r - 1, 0), border_bgr, 1, cv2.LINE_AA)
        cv2.line(b_roi, (r, rh - 1), (rw - r - 1, rh - 1), border_bgr, 1, cv2.LINE_AA)
        cv2.line(b_roi, (0, r), (0, rh - r - 1), border_bgr, 1, cv2.LINE_AA)
        cv2.line(b_roi, (rw - 1, r), (rw - 1, rh - r - 1), border_bgr, 1, cv2.LINE_AA)
        # Rounded corner arcs
        cv2.ellipse(b_roi, (r, r), (r, r), 180, 0, 90, border_bgr, 1, cv2.LINE_AA)
        cv2.ellipse(b_roi, (rw - r - 1, r), (r, r), 270, 0, 90, border_bgr, 1, cv2.LINE_AA)
        cv2.ellipse(b_roi, (r, rh - r - 1), (r, r), 90, 0, 90, border_bgr, 1, cv2.LINE_AA)
        cv2.ellipse(b_roi, (rw - r - 1, rh - r - 1), (r, r), 0, 0, 90, border_bgr, 1, cv2.LINE_AA)
        cv2.addWeighted(b_roi, border_alpha, roi, 1.0 - border_alpha, 0.0, dst=roi)


def _draw_category_micro_icon(
    canvas: np.ndarray,
    cx: int,
    cy: int,
    category: str,
    color_bgr: tuple[int, int, int],
) -> None:
    """Draw a tiny, razor-sharp anti-aliased vector glyph inside the header pill."""
    if category == "fire":
        # Crisp flame diamond/teardrop
        pts = np.array(
            [[cx, cy - 5], [cx + 4, cy + 1], [cx, cy + 5], [cx - 4, cy + 1]],
            dtype=np.int32,
        )
        cv2.fillPoly(canvas, [pts], color_bgr, cv2.LINE_AA)
        cv2.circle(canvas, (cx, cy + 1), 1, (255, 255, 255), -1, cv2.LINE_AA)
    elif category == "smoke":
        # Overlapping cloud puffs
        cv2.circle(canvas, (cx - 2, cy + 1), 3, color_bgr, -1, cv2.LINE_AA)
        cv2.circle(canvas, (cx + 2, cy + 1), 3, color_bgr, -1, cv2.LINE_AA)
        cv2.circle(canvas, (cx, cy - 2), 3, color_bgr, -1, cv2.LINE_AA)
    elif category == "person":
        # Clean head + shoulders silhouette
        cv2.circle(canvas, (cx, cy - 3), 2, color_bgr, -1, cv2.LINE_AA)
        cv2.ellipse(canvas, (cx, cy + 4), (4, 3), 180, 0, 180, color_bgr, -1, cv2.LINE_AA)
    elif category == "vehicle":
        # Sleek vehicle silhouette + two micro wheels
        cv2.rectangle(canvas, (cx - 5, cy - 1), (cx + 5, cy + 2), color_bgr, -1)
        pts = np.array(
            [[cx - 3, cy - 1], [cx - 2, cy - 4], [cx + 2, cy - 4], [cx + 3, cy - 1]],
            dtype=np.int32,
        )
        cv2.fillPoly(canvas, [pts], color_bgr, cv2.LINE_AA)
        cv2.circle(canvas, (cx - 3, cy + 3), 1, (240, 244, 248), -1, cv2.LINE_AA)
        cv2.circle(canvas, (cx + 3, cy + 3), 1, (240, 244, 248), -1, cv2.LINE_AA)
    elif category == "bag":
        # Compact bag rectangle + handle arc
        cv2.rectangle(canvas, (cx - 4, cy - 1), (cx + 4, cy + 4), color_bgr, -1)
        cv2.ellipse(canvas, (cx, cy - 1), (2, 2), 180, 0, 180, color_bgr, 1, cv2.LINE_AA)
    else:
        # Clean rotated diamond pip
        pts = np.array(
            [[cx, cy - 4], [cx + 4, cy], [cx, cy + 4], [cx - 4, cy]],
            dtype=np.int32,
        )
        cv2.fillPoly(canvas, [pts], color_bgr, cv2.LINE_AA)


def _extract_pixel_box(
    det: dict[str, Any],
    width: int,
    height: int,
) -> tuple[int, int, int, int] | None:
    """Resolve pixel xyxy coordinates from either bbox_xyxy or normalized/pixel bbox dict."""
    px = det.get("bbox_xyxy")
    if isinstance(px, (list, tuple)) and len(px) == 4:
        x1, y1, x2, y2 = (int(round(float(v))) for v in px)
    else:
        box = det.get("bbox") or {}
        if not isinstance(box, dict):
            return None
        bx1 = float(box.get("x1", 0.0))
        by1 = float(box.get("y1", 0.0))
        bx2 = float(box.get("x2", 0.0))
        by2 = float(box.get("y2", 0.0))
        if max(bx1, by1, bx2, by2) <= 1.01:
            x1, y1 = int(round(bx1 * width)), int(round(by1 * height))
            x2, y2 = int(round(bx2 * width)), int(round(by2 * height))
        else:
            x1, y1 = int(round(bx1)), int(round(by1))
            x2, y2 = int(round(bx2)), int(round(by2))

    x1 = max(0, min(width - 2, x1))
    y1 = max(0, min(height - 2, y1))
    x2 = max(x1 + 2, min(width - 1, x2))
    y2 = max(y1 + 2, min(height - 1, y2))
    if x2 <= x1 + 1 or y2 <= y1 + 1:
        return None
    return x1, y1, x2, y2


def _rects_overlap(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
    pad: int = 2,
) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def _place_non_overlapping_pill(
    x1: int,
    y1: int,
    y2: int,
    pill_w: int,
    pill_h: int,
    frame_w: int,
    frame_h: int,
    placed: list[tuple[int, int, int, int]],
    top_safe_y: int = 4,
) -> tuple[int, int, int, int]:
    """Choose a clean badge position that avoids colliding with existing badges."""
    px1 = max(4, min(frame_w - pill_w - 4, x1))
    candidates_y = [
        y1 - pill_h - 5,       # Preferred: floating neatly above top-left of box
        y1 + 5,                # Inside top-left of box
        y2 + 5,                # Below bottom-left of box
        y1 - (pill_h + 5) * 2, # Stacked above first pill
    ]
    for cy in candidates_y:
        py1 = max(top_safe_y, min(frame_h - pill_h - 4, cy))
        rect = (px1, py1, px1 + pill_w, py1 + pill_h)
        if not any(_rects_overlap(rect, prev) for prev in placed):
            placed.append(rect)
            return rect

    # Fallback: prefer above box clamped to frame
    py1 = max(top_safe_y, min(frame_h - pill_h - 4, y1 - pill_h - 5))
    rect = (px1, py1, px1 + pill_w, py1 + pill_h)
    placed.append(rect)
    return rect


def _blur_plate_roi(canvas: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> None:
    """Apply strong pixelation + Gaussian blur over a plate ROI so pixels are unreadable (PRV-001)."""
    h_img, w_img = canvas.shape[:2]
    bx1 = max(0, min(w_img - 1, x1 - 4))
    by1 = max(0, min(h_img - 1, y1 - 4))
    bx2 = max(bx1 + 1, min(w_img, x2 + 4))
    by2 = max(by1 + 1, min(h_img, y2 + 4))
    roi = canvas[by1:by2, bx1:bx2]
    if roi.size == 0:
        return
    rh, rw = roi.shape[:2]
    # Downscale heavily + upscale with nearest-neighbor, then Gaussian blur for irreversible visual masking
    small_w = max(2, min(6, rw // 8 or 2))
    small_h = max(2, min(4, rh // 6 or 2))
    pixelated = cv2.resize(
        cv2.resize(roi, (small_w, small_h), interpolation=cv2.INTER_AREA),
        (rw, rh),
        interpolation=cv2.INTER_NEAREST,
    )
    k = max(11, ((min(rw, rh) // 2) | 1))
    canvas[by1:by2, bx1:bx2] = cv2.GaussianBlur(pixelated, (k, k), 0)


def draw_professional_detections(
    frame_bgr: np.ndarray,
    detections: list[dict[str, Any]],
    *,
    default_model_role: str | None = None,
    top_safe_y: int = 4,
    mask_plates: bool = False,
) -> np.ndarray:
    """Render commercial-grade VIMAS Pro detection boxes, anchors, and glass badges.

    When ``mask_plates=True`` (for viewers lacking ``vehicles.read_full``), blurs detected
    license-plate pixel regions on the frame and masks rendered plate text (VIMAS-AUD-PRV-001).
    """
    canvas = frame_bgr.copy()
    if not detections:
        return canvas

    height, width = canvas.shape[:2]
    min_dim = min(width, height)
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = max(0.38, min(0.56, min_dim / 960.0))
    id_scale = max(0.34, font_scale * 0.88)
    text_thick = 1
    bracket_thick = 3 if min_dim >= 500 else 2
    shadow_thick = bracket_thick + 2

    # Draw non-hazard objects first so fire/smoke hazards always layer cleanly on top
    ordered: list[tuple[int, dict[str, Any], DetectionBoxStyle, tuple[int, int, int, int]]] = []
    for idx, det in enumerate(detections):
        coords = _extract_pixel_box(det, width, height)
        if coords is None:
            continue
        cname = str(det.get("class_name") or "object")
        role = str(det.get("source_model") or default_model_role or "")
        style = resolve_detection_style(cname, role)
        ordered.append((idx, det, style, coords))

    ordered.sort(key=lambda item: (1 if item[2].is_hazard else 0, item[0]))

    # Pass 1: Draw all box fills, perimeters, shadowed corner brackets & precision anchors
    for _, det, style, (x1, y1, x2, y2) in ordered:
        bw = x2 - x1
        bh = y2 - y1
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2
        accent = style.accent_bgr
        glow = style.glow_bgr

        # 1. Translucent interior fill (ROI-localized for CPU efficiency)
        _blend_rect_roi(canvas, x1, y1, x2, y2, accent, style.fill_alpha)

        # 2. Subtle hairline perimeter + optional outer hazard glow
        perim_roi = canvas[max(0, y1 - 3):min(height, y2 + 4), max(0, x1 - 3):min(width, x2 + 4)]
        if perim_roi.size > 0:
            ox = max(0, x1 - 3)
            oy = max(0, y1 - 3)
            tmp = perim_roi.copy()
            cv2.rectangle(tmp, (x1 - ox, y1 - oy), (x2 - ox, y2 - oy), accent, 1, cv2.LINE_AA)
            if style.is_hazard and x1 >= 2 and y1 >= 2 and x2 < width - 2 and y2 < height - 2:
                cv2.rectangle(
                    tmp,
                    (x1 - ox - 2, y1 - oy - 2),
                    (x2 - ox + 2, y2 - oy + 2),
                    glow,
                    1,
                    cv2.LINE_AA,
                )
            cv2.addWeighted(tmp, 0.52, perim_roi, 0.48, 0.0, dst=perim_roi)

        # 3. Sculpted 4-corner tactical L-brackets with dark contrast under-shadow
        arm = max(8, min(26, int(min(bw, bh) * 0.24)))
        corner_polylines = [
            np.array([[x1, y1 + arm], [x1, y1], [x1 + arm, y1]], dtype=np.int32),
            np.array([[x2 - arm, y1], [x2, y1], [x2, y1 + arm]], dtype=np.int32),
            np.array([[x1, y2 - arm], [x1, y2], [x1 + arm, y2]], dtype=np.int32),
            np.array([[x2 - arm, y2], [x2, y2], [x2, y2 - arm]], dtype=np.int32),
        ]
        for pts in corner_polylines:
            cv2.polylines(canvas, [pts], False, COLOR_SHADOW_DARK, shadow_thick, cv2.LINE_AA)
            cv2.polylines(canvas, [pts], False, accent, bracket_thick, cv2.LINE_AA)

        # Crisp micro-specular vertex pips inside corners
        for vx, vy in ((x1, y1), (x2, y1), (x1, y2), (x2, y2)):
            cv2.circle(canvas, (vx, vy), 1, glow, -1, cv2.LINE_AA)

        # 4. Semantic precision markers by class category
        if style.category == "person" and bw >= 18 and bh >= 30:
            tick = max(3, min(6, bw // 10))
            cv2.line(canvas, (x1 + 1, cy), (x1 + tick, cy), accent, 1, cv2.LINE_AA)
            cv2.line(canvas, (x2 - tick, cy), (x2 - 1, cy), accent, 1, cv2.LINE_AA)
            r_out = 6 if min_dim >= 500 else 4
            r_in = 3 if min_dim >= 500 else 2
            cv2.circle(canvas, (cx, y2), r_out + 1, COLOR_SHADOW_DARK, 2, cv2.LINE_AA)
            cv2.circle(canvas, (cx, y2), r_out, accent, 1, cv2.LINE_AA)
            cv2.circle(canvas, (cx, y2), r_in, glow, -1, cv2.LINE_AA)
        elif style.category == "vehicle" and bw >= 28 and bh >= 20:
            bar_half = max(8, min(32, bw // 5))
            cv2.line(canvas, (cx - bar_half, y2), (cx + bar_half, y2), COLOR_SHADOW_DARK, 5, cv2.LINE_AA)
            cv2.line(canvas, (cx - bar_half, y2), (cx + bar_half, y2), glow, 2, cv2.LINE_AA)
            ret = 4
            cv2.line(canvas, (cx - ret, cy), (cx + ret, cy), accent, 1, cv2.LINE_AA)
            cv2.line(canvas, (cx, cy - ret), (cx, cy + ret), accent, 1, cv2.LINE_AA)
            # Optional ANPR license-plate precision sub-box inside the vehicle frame
            pb = det.get("plate_bbox")
            if isinstance(pb, dict):
                try:
                    raw_px1 = float(pb.get("x1", 0))
                    raw_py1 = float(pb.get("y1", 0))
                    raw_px2 = float(pb.get("x2", 0))
                    raw_py2 = float(pb.get("y2", 0))
                    if max(abs(raw_px1), abs(raw_py1), abs(raw_px2), abs(raw_py2)) <= 1.5 and width > 2 and height > 2:
                        raw_px1 *= width
                        raw_px2 *= width
                        raw_py1 *= height
                        raw_py2 *= height
                    px1 = max(0, min(width - 2, int(round(raw_px1))))
                    py1 = max(0, min(height - 2, int(round(raw_py1))))
                    px2 = max(px1 + 2, min(width - 1, int(round(raw_px2))))
                    py2 = max(py1 + 2, min(height - 1, int(round(raw_py2))))
                    if mask_plates:
                        _blur_plate_roi(canvas, px1, py1, px2, py2)
                    _blend_rect_roi(canvas, px1, py1, px2, py2, COLOR_PLATE_BGR, 0.22)
                    p_arm = max(4, min(12, int(min(px2 - px1, py2 - py1) * 0.35)))
                    p_corners = [
                        np.array([[px1, py1 + p_arm], [px1, py1], [px1 + p_arm, py1]], dtype=np.int32),
                        np.array([[px2 - p_arm, py1], [px2, py1], [px2, py1 + p_arm]], dtype=np.int32),
                        np.array([[px1, py2 - p_arm], [px1, py2], [px1 + p_arm, py2]], dtype=np.int32),
                        np.array([[px2 - p_arm, py2], [px2, py2], [px2, py2 - p_arm]], dtype=np.int32),
                    ]
                    for pts in p_corners:
                        cv2.polylines(canvas, [pts], False, COLOR_SHADOW_DARK, 3, cv2.LINE_AA)
                        cv2.polylines(canvas, [pts], False, COLOR_PLATE_BGR, 2, cv2.LINE_AA)
                except (TypeError, ValueError):
                    pass
            elif mask_plates and str(det.get("plate_text") or "").strip():
                # Fallback visual privacy blur over lower half of vehicle when plate_bbox is absent
                _blur_plate_roi(canvas, x1, y1 + bh // 2, x2, y2)
        elif style.is_hazard and bw >= 20 and bh >= 20:
            hpts = np.array(
                [[cx, max(0, y1 - 3)], [cx + 4, y1], [cx, min(height - 1, y1 + 3)], [cx - 4, y1]],
                dtype=np.int32,
            )
            cv2.fillPoly(canvas, [hpts], glow, cv2.LINE_AA)

    # Pass 2: Draw all sleek dark-glass floating header pills on top of boxes (zero bracket cross-over)
    placed_pills: list[tuple[int, int, int, int]] = []
    for _, det, style, (x1, y1, x2, y2) in ordered:
        accent = style.accent_bgr
        glow = style.glow_bgr

        conf = max(0.0, min(1.0, float(det.get("confidence") or 0.0)))
        tid = det.get("tracking_id", det.get("track_id"))
        cls_text = style.display_label.upper()
        conf_text = f"{int(round(conf * 100))}%"
        tid_text = f"#{tid}" if tid is not None and str(tid) != "" else ""

        (cls_w, cls_h), cls_base = cv2.getTextSize(cls_text, font, font_scale, text_thick)
        (conf_w, _), _ = cv2.getTextSize(conf_text, font, id_scale, text_thick)
        tid_w = 0
        if tid_text:
            (tid_w, _), _ = cv2.getTextSize(tid_text, font, id_scale, text_thick)

        icon_slot = 18
        left_bar = 4
        gap = 7
        pad_r = 8
        tid_chip_w = (tid_w + 10) if tid_text else 0
        pill_w = left_bar + icon_slot + cls_w + gap + conf_w + (gap + tid_chip_w if tid_chip_w else 0) + pad_r
        pill_w = min(width - 8, pill_w)
        pill_h = cls_h + cls_base + 12

        px1, py1, px2, py2 = _place_non_overlapping_pill(
            x1,
            y1,
            y2,
            pill_w,
            pill_h,
            width,
            height,
            placed_pills,
            top_safe_y=top_safe_y,
        )

        _draw_rounded_rect_roi(
            canvas,
            px1,
            py1,
            px2,
            py2,
            COLOR_GLASS_BG,
            alpha=0.88,
            radius=6,
            border_bgr=accent,
            border_alpha=0.72,
        )

        cv2.rectangle(canvas, (px1 + 1, py1 + 3), (px1 + left_bar, py2 - 4), accent, -1)

        icon_cx = px1 + left_bar + 9
        icon_cy = py1 + (pill_h - 2) // 2
        _draw_category_micro_icon(canvas, icon_cx, icon_cy, style.category, glow if style.is_hazard else accent)

        text_y = py1 + (pill_h - 2 + cls_h) // 2 - 1
        cur_x = px1 + left_bar + icon_slot
        cv2.putText(
            canvas,
            cls_text,
            (cur_x, text_y),
            font,
            font_scale,
            COLOR_TEXT_LIGHT,
            text_thick,
            cv2.LINE_AA,
        )
        cur_x += cls_w + gap

        if cur_x + conf_w < px2 - 2:
            cv2.putText(
                canvas,
                conf_text,
                (cur_x, text_y),
                font,
                id_scale,
                glow if style.is_hazard else COLOR_TEXT_MUTED,
                text_thick,
                cv2.LINE_AA,
            )
            cur_x += conf_w + gap

        if tid_text and cur_x + tid_chip_w <= px2 - 2:
            sub_y1 = py1 + 3
            sub_y2 = py2 - 5
            _blend_rect_roi(canvas, cur_x, sub_y1, cur_x + tid_chip_w, sub_y2, accent, 0.24)
            cv2.putText(
                canvas,
                tid_text,
                (cur_x + 5, text_y),
                font,
                id_scale,
                glow,
                text_thick,
                cv2.LINE_AA,
            )

        # Bottom sleek 2px confidence bar neatly inset inside rounded corners
        bar_y = py2 - 3
        bar_x1 = px1 + left_bar + 4
        bar_x2 = px2 - 6
        if bar_x2 > bar_x1 + 4:
            cv2.line(canvas, (bar_x1, bar_y), (bar_x2, bar_y), (62, 56, 48), 2, cv2.LINE_AA)
            fill_x2 = bar_x1 + max(2, int((bar_x2 - bar_x1) * conf))
            cv2.line(canvas, (bar_x1, bar_y), (fill_x2, bar_y), accent, 2, cv2.LINE_AA)

        # Optional ANPR Plate & Vehicle Attributes secondary glass chip (for vehicle boxes)
        plate_txt_raw = str(det.get("plate_text") or "").strip()
        if mask_plates and plate_txt_raw:
            from app.services.vehicles.plates import mask_plate_for_viewer

            plate_txt_raw = mask_plate_for_viewer(plate_txt_raw) or "***"
        v_color = str(det.get("vehicle_color") or "").strip().capitalize()
        v_type = str(det.get("vehicle_type") or "").strip().upper()
        v_make = str(det.get("vehicle_make") or "").strip()
        if plate_txt_raw or v_color or v_make:
            plate_conf = det.get("plate_confidence")
            uncertain_mark = "?" if (plate_txt_raw and plate_conf is not None and float(plate_conf) < 0.70) else ""
            sub_parts: list[str] = []
            if plate_txt_raw:
                sub_parts.append(f"{plate_txt_raw}{uncertain_mark}")
            attr_desc = " ".join(p for p in (v_color, v_make, v_type if not v_make else "") if p)
            if attr_desc:
                sub_parts.append(attr_desc)
            sub_label = " | ".join(sub_parts)
            (sw, sh), sbase = cv2.getTextSize(sub_label, font, id_scale, text_thick)
            sp_w = min(width - 8, sw + 16)
            sp_h = sh + sbase + 8
            spx1 = max(4, min(width - sp_w - 4, px1))
            spy1 = min(height - sp_h - 4, py2 + 2)
            spx2 = spx1 + sp_w
            spy2 = spy1 + sp_h
            if spy2 < height - 2:
                _draw_rounded_rect_roi(
                    canvas,
                    spx1,
                    spy1,
                    spx2,
                    spy2,
                    COLOR_GLASS_BG,
                    alpha=0.88,
                    radius=5,
                    border_bgr=COLOR_PLATE_BGR if plate_txt_raw else accent,
                    border_alpha=0.82,
                )
                cv2.putText(
                    canvas,
                    sub_label,
                    (spx1 + 8, spy1 + (sp_h + sh) // 2 - 1),
                    font,
                    id_scale,
                    COLOR_PLATE_GLOW if plate_txt_raw else COLOR_TEXT_LIGHT,
                    text_thick,
                    cv2.LINE_AA,
                )
                placed_pills.append((spx1, spy1, spx2, spy2))

    return canvas


def draw_frame_telemetry_hud(
    canvas: np.ndarray,
    *,
    primary_text: str,
    status_text: str,
    accent_bgr: tuple[int, int, int],
    class_counts: list[tuple[str, int, tuple[int, int, int]]] | None = None,
) -> int:
    """Draw a sleek rounded dark-glass top-left frame HUD bar; returns bottom Y."""
    height, width = canvas.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(0.36, min(0.50, width / 1180.0))

    (p_w, p_h), p_base = cv2.getTextSize(primary_text, font, scale, 1)
    (s_w, _), _ = cv2.getTextSize(status_text, font, scale, 1)

    chips_w = 0
    chip_layouts: list[tuple[str, int, tuple[int, int, int]]] = []
    for label, count, col in (class_counts or [])[:4]:
        chip_txt = f"{label} x{count}"
        (cw, _), _ = cv2.getTextSize(chip_txt, font, scale * 0.92, 1)
        chip_layouts.append((chip_txt, cw + 12, col))
        chips_w += cw + 18

    hud_x1 = 8
    hud_y1 = 8
    hud_h = p_h + p_base + 14
    hud_w = min(width - 16, 26 + p_w + 14 + s_w + (10 + chips_w if chip_layouts else 0) + 12)
    hud_x2 = hud_x1 + hud_w
    hud_y2 = hud_y1 + hud_h

    _draw_rounded_rect_roi(
        canvas,
        hud_x1,
        hud_y1,
        hud_x2,
        hud_y2,
        COLOR_GLASS_BG,
        alpha=0.84,
        radius=8,
        border_bgr=accent_bgr,
        border_alpha=0.58,
    )

    # Status beacon dot
    dot_x = hud_x1 + 13
    dot_y = hud_y1 + hud_h // 2
    cv2.circle(canvas, (dot_x, dot_y), 4, accent_bgr, -1, cv2.LINE_AA)

    text_y = hud_y1 + (hud_h + p_h) // 2 - 1
    cx = hud_x1 + 24
    cv2.putText(canvas, primary_text, (cx, text_y), font, scale, COLOR_TEXT_LIGHT, 1, cv2.LINE_AA)
    cx += p_w + 8

    # Subtle vertical separator
    if cx + 6 < hud_x2:
        cv2.line(canvas, (cx, hud_y1 + 6), (cx, hud_y2 - 6), (92, 84, 74), 1, cv2.LINE_AA)
        cx += 8

    if cx + s_w < hud_x2 - 4:
        cv2.putText(canvas, status_text, (cx, text_y), font, scale, accent_bgr, 1, cv2.LINE_AA)
        cx += s_w + 10

    # Compact per-class count chips
    for chip_txt, chip_w, col in chip_layouts:
        if cx + chip_w > hud_x2 - 6:
            break
        _blend_rect_roi(canvas, cx, hud_y1 + 4, cx + chip_w, hud_y2 - 4, col, 0.24)
        cv2.putText(
            canvas,
            chip_txt,
            (cx + 6, text_y),
            font,
            scale * 0.92,
            COLOR_TEXT_LIGHT,
            1,
            cv2.LINE_AA,
        )
        cx += chip_w + 6

    return hud_y2 + 4
