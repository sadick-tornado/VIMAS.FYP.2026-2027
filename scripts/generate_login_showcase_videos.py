#!/usr/bin/env python3
"""
Generate 10 short (8-second) local H.264 MP4 detection & alert showcase videos
for the VIMAS Login / Register visual window.

Every clip is built from verified local WebP photography under
`frontend/public/assets/vimas/` with pixel-accurate overlays aligned to real
objects in each scene, demonstrating 10 distinct detection scenarios and how
VIMAS packages evidence and dispatches operator alerts.

Outputs:
  frontend/public/assets/vimas/videos/01-fire-smoke-alert.mp4
  ...
  frontend/public/assets/vimas/videos/10-operator-alert-dispatch.mp4
"""

from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = ROOT / "frontend" / "public" / "assets" / "vimas"
OUT_DIR = ASSETS_DIR / "videos"

W, H = 960, 540
FPS = 24
DURATION_SEC = 8.0
TOTAL_FRAMES = int(FPS * DURATION_SEC)  # 192 frames = exactly 8.0 seconds

FONT_BOLD_PATH = "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf"
FONT_REG_PATH = "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Regular.ttf"


def load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    path = FONT_BOLD_PATH if bold else FONT_REG_PATH
    return ImageFont.truetype(path, size=size)


F_MICRO = load_font(10, True)
F_SMALL = load_font(12, True)
F_SMALL_REG = load_font(12, False)
F_MED = load_font(14, True)
F_TITLE = load_font(16, True)
F_PLATE = load_font(22, True)


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def ease_out_cubic(x: float) -> float:
    x = clamp(x)
    return 1.0 - (1.0 - x) ** 3


def ease_in_out_cubic(x: float) -> float:
    x = clamp(x)
    return 4 * x * x * x if x < 0.5 else 1 - ((-2 * x + 2) ** 3) / 2


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def load_scene(rel_path: str) -> Image.Image:
    img = Image.open(ASSETS_DIR / rel_path).convert("RGB")
    if img.size != (W, H):
        img = img.resize((W, H), Image.Resampling.LANCZOS)
    return img


def load_scene_hd(rel_path: str) -> Image.Image:
    """Load at full native 1280x720 for ultra-sharp zoom-out / crop rendering."""
    return Image.open(ASSETS_DIR / rel_path).convert("RGB")


def crop_zoom_frame(
    hd_img: Image.Image,
    center_nx: float,
    center_ny: float,
    zoom: float,
) -> Image.Image:
    """Extract a smoothly zoomed crop centered on (center_nx, center_ny) and resize to WxH."""
    iw, ih = hd_img.size
    zoom = max(1.0, zoom)
    cw = iw / zoom
    ch = ih / zoom
    cx = center_nx * iw
    cy = center_ny * ih
    x1 = clamp(cx - cw / 2.0, 0.0, iw - cw)
    y1 = clamp(cy - ch / 2.0, 0.0, ih - ch)
    cropped = hd_img.crop((x1, y1, x1 + cw, y1 + ch))
    return cropped.resize((W, H), Image.Resampling.LANCZOS)


def map_norm_point_under_zoom(
    nx: float,
    ny: float,
    center_nx: float,
    center_ny: float,
    zoom: float,
) -> tuple[float, float]:
    """Map normalized full-scene coordinates to output pixel coordinates under crop_zoom_frame."""
    zoom = max(1.0, zoom)
    cw = 1.0 / zoom
    ch = 1.0 / zoom
    x1 = clamp(center_nx - cw / 2.0, 0.0, 1.0 - cw)
    y1 = clamp(center_ny - ch / 2.0, 0.0, 1.0 - ch)
    ox = ((nx - x1) / cw) * W
    oy = ((ny - y1) / ch) * H
    return ox, oy


def draw_rounded_panel(
    overlay: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    fill: tuple[int, int, int, int],
    outline: tuple[int, int, int, int] | None = None,
    radius: int = 10,
    width: int = 1,
) -> None:
    overlay.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def draw_camera_hud(
    draw: ImageDraw.ImageDraw,
    cam_label: str,
    model_tag: str,
    t: float,
    status_color: tuple[int, int, int] = (16, 185, 129),
) -> None:
    """Subtle top-left live AI preview HUD positioned cleanly below the SPA brand bar."""
    y0 = 78
    x0 = 22
    pulse = 0.55 + 0.45 * math.sin(t * 5.0)
    dot_a = int(170 + 85 * pulse)

    pill_text = f"  {cam_label}  ·  {model_tag}"
    tw = draw.textlength(pill_text, font=F_MICRO)
    box = (x0, y0, x0 + tw + 26, y0 + 24)
    draw_rounded_panel(
        draw,
        box,
        fill=(10, 16, 28, 185),
        outline=(255, 255, 255, 42),
        radius=12,
    )
    draw.ellipse((x0 + 9, y0 + 8, x0 + 17, y0 + 16), fill=(*status_color, dot_a))
    draw.text((x0 + 18, y0 + 6), pill_text, font=F_MICRO, fill=(235, 242, 255, 240))


def _draw_pillow_micro_icon(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    category: str,
    color: tuple[int, int, int],
    alpha: int,
) -> None:
    r, g, b = color
    c = (r, g, b, alpha)
    if category == "fire":
        draw.polygon([(cx, cy - 5), (cx + 4, cy + 1), (cx, cy + 5), (cx - 4, cy + 1)], fill=c)
        draw.ellipse((cx - 1.3, cy - 0.5, cx + 1.3, cy + 2.1), fill=(255, 255, 255, alpha))
    elif category == "smoke":
        draw.ellipse((cx - 4.5, cy - 1.2, cx + 0.5, cy + 3.8), fill=c)
        draw.ellipse((cx - 0.5, cy - 1.2, cx + 4.5, cy + 3.8), fill=c)
        draw.ellipse((cx - 2.6, cy - 4.0, cx + 2.6, cy + 1.2), fill=c)
    elif category == "person":
        draw.ellipse((cx - 2.2, cy - 4.8, cx + 2.2, cy - 0.4), fill=c)
        draw.pieslice((cx - 4.2, cy + 0.2, cx + 4.2, cy + 7.6), 180, 360, fill=c)
    elif category == "vehicle":
        draw.rectangle((cx - 5, cy - 1, cx + 5, cy + 2.2), fill=c)
        draw.polygon([(cx - 3.2, cy - 1), (cx - 1.8, cy - 4), (cx + 1.8, cy - 4), (cx + 3.2, cy - 1)], fill=c)
        draw.ellipse((cx - 3.8, cy + 1.8, cx - 1.6, cy + 4.0), fill=(240, 244, 248, alpha))
        draw.ellipse((cx + 1.6, cy + 1.8, cx + 3.8, cy + 4.0), fill=(240, 244, 248, alpha))
    else:
        draw.polygon([(cx, cy - 4), (cx + 4, cy), (cx, cy + 4), (cx - 4, cy)], fill=c)


def _infer_showcase_category(label: str) -> str:
    up = label.upper()
    if "FIRE" in up or "HEAT" in up:
        return "fire"
    if "SMOKE" in up:
        return "smoke"
    if "PERSON" in up:
        return "person"
    if any(k in up for k in ("CAR", "VEHICLE", "BUS", "FORKLIFT", "PLATE")):
        return "vehicle"
    return "general"


def draw_detection_box(
    draw: ImageDraw.ImageDraw,
    box_px: tuple[float, float, float, float],
    label: str,
    color: tuple[int, int, int],
    alpha_factor: float = 1.0,
    pulse_phase: float = 0.0,
    label_below: bool = False,
) -> None:
    """Signature VIMAS Pro tactical corner box, precision anchors & dark-glass header pill."""
    if alpha_factor <= 0.01:
        return
    x1, y1, x2, y2 = box_px
    bw_box = x2 - x1
    bh_box = y2 - y1
    if bw_box <= 4 or bh_box <= 4:
        return

    category = _infer_showcase_category(label)
    is_hazard = category in ("fire", "smoke")
    r, g, b = color
    glow = (min(255, r + 65), min(255, g + 65), min(255, b + 65))
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0

    a_fill = int(((36 if is_hazard else 24) + 10 * math.sin(pulse_phase)) * alpha_factor)
    a_line = int(245 * alpha_factor)
    a_soft = int(125 * alpha_factor)
    a_shadow = int(185 * alpha_factor)

    # 1. Translucent tinted fill + refined hairline perimeter (+ outer hazard halo)
    draw.rectangle((x1, y1, x2, y2), fill=(r, g, b, a_fill), outline=(r, g, b, a_soft), width=1)
    if is_hazard:
        draw.rectangle((x1 - 2, y1 - 2, x2 + 2, y2 + 2), outline=(*glow, int(105 * alpha_factor)), width=1)

    # 2. Sculpted 4-corner L-brackets with dark contrast under-shadow
    arm = max(8.0, min(22.0, min(bw_box, bh_box) * 0.25))
    corners = [
        [(x1, y1 + arm), (x1, y1), (x1 + arm, y1)],
        [(x2 - arm, y1), (x2, y1), (x2, y1 + arm)],
        [(x1, y2 - arm), (x1, y2), (x1 + arm, y2)],
        [(x2 - arm, y2), (x2, y2), (x2, y2 - arm)],
    ]
    for pts in corners:
        draw.line(pts, fill=(8, 12, 22, a_shadow), width=5, joint="curve")
        draw.line(pts, fill=(r, g, b, a_line), width=3, joint="curve")
    for vx, vy in ((x1, y1), (x2, y1), (x1, y2), (x2, y2)):
        draw.ellipse((vx - 1.2, vy - 1.2, vx + 1.2, vy + 1.2), fill=(*glow, a_line))

    # 3. Class-specific precision anchors
    if category == "person" and bw_box >= 16 and bh_box >= 28:
        tick = max(3.0, min(6.0, bw_box * 0.10))
        draw.line([(x1 + 1, cy), (x1 + tick, cy)], fill=(r, g, b, a_line), width=1)
        draw.line([(x2 - tick, cy), (x2 - 1, cy)], fill=(r, g, b, a_line), width=1)
        draw.ellipse((cx - 6, y2 - 6, cx + 6, y2 + 6), outline=(8, 12, 22, a_shadow), width=2)
        draw.ellipse((cx - 5, y2 - 5, cx + 5, y2 + 5), outline=(r, g, b, a_line), width=1)
        draw.ellipse((cx - 2.5, y2 - 2.5, cx + 2.5, y2 + 2.5), fill=(*glow, a_line))
    elif category == "vehicle" and bw_box >= 24 and bh_box >= 18:
        half_bar = max(8.0, min(28.0, bw_box * 0.20))
        draw.line([(cx - half_bar, y2), (cx + half_bar, y2)], fill=(8, 12, 22, a_shadow), width=5)
        draw.line([(cx - half_bar, y2), (cx + half_bar, y2)], fill=(*glow, a_line), width=2)
        draw.line([(cx - 4, cy), (cx + 4, cy)], fill=(r, g, b, a_soft), width=1)
        draw.line([(cx, cy - 4), (cx, cy + 4)], fill=(r, g, b, a_soft), width=1)
    elif is_hazard and bw_box >= 18 and bh_box >= 18:
        draw.polygon([(cx, y1 - 3.5), (cx + 4, y1), (cx, y1 + 3.5), (cx - 4, y1)], fill=(*glow, a_line))

    # 4. Sleek dark-glass floating header pill with left bar, micro-icon & confidence bar
    tw = draw.textlength(label, font=F_MICRO)
    left_bar = 4
    icon_slot = 16
    pad_r = 9
    pill_w = left_bar + icon_slot + tw + pad_r
    lh = 23
    lx1 = clamp(x1, 14, W - pill_w - 14)
    ly1 = (y2 + 5) if label_below or y1 < 110 else (y1 - lh - 5)
    ly1 = clamp(ly1, 104, H - 150)

    draw_rounded_panel(
        draw,
        (lx1, ly1, lx1 + pill_w, ly1 + lh),
        fill=(11, 18, 28, int(226 * alpha_factor)),
        outline=(r, g, b, int(195 * alpha_factor)),
        radius=6,
        width=1,
    )
    draw.rectangle((lx1 + 1, ly1 + 3, lx1 + left_bar, ly1 + lh - 4), fill=(r, g, b, a_line))
    _draw_pillow_micro_icon(draw, lx1 + left_bar + 8, ly1 + (lh - 2) / 2.0, category, glow if is_hazard else color, a_line)
    draw.text(
        (lx1 + left_bar + icon_slot, ly1 + 5),
        label,
        font=F_MICRO,
        fill=(248, 250, 252, int(255 * alpha_factor)),
    )
    # Sleek 2px bottom confidence/lock bar inset inside rounded corners
    bx1, bx2 = lx1 + left_bar + 4, lx1 + pill_w - 6
    by = ly1 + lh - 3
    if bx2 > bx1 + 6:
        draw.line([(bx1, by), (bx2, by)], fill=(54, 62, 76, int(180 * alpha_factor)), width=2)
        draw.line([(bx1, by), (bx1 + (bx2 - bx1) * 0.92, by)], fill=(r, g, b, a_line), width=2)


def draw_polygon_zone(
    draw: ImageDraw.ImageDraw,
    norm_points: list[tuple[float, float]],
    color: tuple[int, int, int],
    zone_label: str,
    fill_alpha: int = 44,
    line_alpha: int = 215,
) -> None:
    pts = [(nx * W, ny * H) for nx, ny in norm_points]
    r, g, b = color
    draw.polygon(pts, fill=(r, g, b, fill_alpha))
    closed = pts + [pts[0]]
    draw.line(closed, fill=(r, g, b, line_alpha), width=2)
    for px, py in pts:
        draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=(r, g, b, 245))

    # Compact zone tag at top-left vertex
    lx = min(p[0] for p in pts) + 8
    ly = min(p[1] for p in pts) + 6
    tw = draw.textlength(zone_label, font=F_MICRO)
    draw_rounded_panel(
        draw,
        (lx, ly, lx + tw + 14, ly + 19),
        fill=(10, 16, 28, 195),
        outline=(r, g, b, 210),
        radius=5,
    )
    draw.text((lx + 7, ly + 4), zone_label, font=F_MICRO, fill=(r, g, b, 255))


def draw_virtual_line(
    draw: ImageDraw.ImageDraw,
    p1: tuple[float, float],
    p2: tuple[float, float],
    color: tuple[int, int, int],
    label: str,
    t: float,
    triggered: bool = False,
) -> None:
    x1, y1 = p1[0] * W, p1[1] * H
    x2, y2 = p2[0] * W, p2[1] * H
    r, g, b = color
    glow_w = 9 if triggered else 6
    draw.line([(x1, y1), (x2, y2)], fill=(r, g, b, 70 if not triggered else 120), width=glow_w)
    draw.line([(x1, y1), (x2, y2)], fill=(r, g, b, 245), width=3)
    for px, py in [(x1, y1), (x2, y2)]:
        draw.ellipse((px - 5, py - 5, px + 5, py + 5), fill=(r, g, b, 255), outline=(255, 255, 255, 220), width=1)

    # Normal direction arrow at midpoint
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    dx, dy = x2 - x1, y2 - y1
    length = max(1.0, math.hypot(dx, dy))
    nx, ny = -dy / length, dx / length
    shift = 4.0 * math.sin(t * 6.0)
    ax, ay = mx + nx * (22 + shift), my + ny * (22 + shift)
    draw.line([(mx, my), (ax, ay)], fill=(r, g, b, 240), width=2)
    draw.ellipse((ax - 3.5, ay - 3.5, ax + 3.5, ay + 3.5), fill=(255, 255, 255, 240))

    tw = draw.textlength(label, font=F_MICRO)
    draw_rounded_panel(
        draw,
        (mx - tw / 2 - 8, my - 26, mx + tw / 2 + 8, my - 7),
        fill=(10, 16, 28, 210),
        outline=(r, g, b, 220),
        radius=5,
    )
    draw.text((mx - tw / 2, my - 22), label, font=F_MICRO, fill=(r, g, b, 255))


def draw_alert_dispatch_card(
    draw: ImageDraw.ImageDraw,
    t: float,
    start_t: float,
    severity_label: str,
    title: str,
    detail: str,
    accent: tuple[int, int, int],
    y_top: float = 264.0,
) -> None:
    """
    Animated right-hand VIMAS Alert Dispatch card demonstrating how detections
    become packaged evidence and sent alerts. Stays cleanly in y=0.15..0.70 safe band.
    """
    if t < start_t:
        return
    p = ease_out_cubic((t - start_t) / 0.52)
    card_w = 308
    card_h = 98
    x_final = W - card_w - 22
    x1 = lerp(W + 20, x_final, p)
    y1 = y_top
    x2 = x1 + card_w
    y2 = y1 + card_h

    r, g, b = accent
    a_bg = int(228 * p)
    draw_rounded_panel(
        draw,
        (x1, y1, x2, y2),
        fill=(11, 18, 32, a_bg),
        outline=(r, g, b, int(230 * p)),
        radius=12,
        width=2,
    )
    # Accent bar on left edge
    draw.rounded_rectangle(
        (x1 + 2, y1 + 10, x1 + 6, y2 - 10),
        radius=3,
        fill=(r, g, b, int(255 * p)),
    )

    # Top row: pulsing beacon + ALERT SENT pill + timestamp badge
    pulse = 0.5 + 0.5 * math.sin((t - start_t) * 7.0)
    draw.ellipse((x1 + 16, y1 + 13, x1 + 26, y1 + 23), fill=(r, g, b, int((150 + 105 * pulse) * p)))
    draw.text((x1 + 32, y1 + 12), f"ALERT SENT  ·  {severity_label}", font=F_MICRO, fill=(r, g, b, int(255 * p)))

    # Title & detail
    draw.text((x1 + 16, y1 + 31), title, font=F_MED, fill=(248, 250, 252, int(255 * p)))
    draw.text((x1 + 16, y1 + 51), detail, font=F_SMALL_REG, fill=(186, 198, 218, int(245 * p)))

    # Bottom 3-step pipeline progression bar (Detected -> Evidence -> Dispatched)
    stage_t = t - start_t
    steps = [
        ("Detected", stage_t >= 0.0),
        ("Evidence Saved", stage_t >= 0.45),
        ("Notified", stage_t >= 0.95),
    ]
    sx = x1 + 16
    sy = y1 + 74
    for step_label, done in steps:
        col = (52, 211, 153) if done else (148, 163, 184)
        tw = draw.textlength(step_label, font=F_MICRO)
        pill_w = tw + 22
        draw_rounded_panel(
            draw,
            (sx, sy - 2, sx + pill_w, sy + 15),
            fill=(*col, int(34 * p)),
            outline=(*col, int(145 * p)),
            radius=6,
        )
        # Draw crisp vector checkmark (or pending dot) instead of missing font glyph
        if done:
            cx, cy = sx + 6, sy + 7
            draw.line(
                [(cx, cy), (cx + 2.6, cy + 2.8), (cx + 7.2, cy - 2.6)],
                fill=(*col, int(255 * p)),
                width=2,
            )
        else:
            draw.ellipse((sx + 7, sy + 4, sx + 12, sy + 9), fill=(*col, int(220 * p)))
        draw.text((sx + 16, sy + 1), step_label, font=F_MICRO, fill=(*col, int(255 * p)))
        sx += pill_w + 8


def draw_metric_chip(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    label: str,
    value: str,
    accent: tuple[int, int, int],
) -> None:
    tw_l = draw.textlength(label, font=F_MICRO)
    tw_v = draw.textlength(value, font=F_MED)
    w = max(tw_l, tw_v) + 26
    draw_rounded_panel(
        draw,
        (x, y, x + w, y + 42),
        fill=(10, 16, 28, 200),
        outline=(*accent, 190),
        radius=10,
    )
    draw.text((x + 12, y + 6), label, font=F_MICRO, fill=(180, 194, 216, 235))
    draw.text((x + 12, y + 20), value, font=F_MED, fill=(*accent, 255))


def draw_scan_sweep(draw: ImageDraw.ImageDraw, t: float, end_t: float = 2.0, color=(56, 189, 248)) -> None:
    if t > end_t:
        return
    p = t / end_t
    y = lerp(95, H - 145, p)
    fade = math.sin(p * math.pi)
    draw.line([(20, y), (W - 20, y)], fill=(*color, int(130 * fade)), width=2)
    draw.rectangle((20, max(78, y - 14), W - 20, y), fill=(*color, int(22 * fade)))


# =============================================================================
# 10 SCENARIO RENDERERS
# =============================================================================


def make_video_01_fire_smoke() -> Callable[[int], Image.Image]:
    base = load_scene("scenarios/fire-smoke-awareness.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_scan_sweep(d, t, end_t=1.6, color=(245, 158, 11))
        draw_camera_hud(d, "CAM-01 UTILITY ROOM", "DUAL MODEL: YOLO26n + FIRE/SMOKE ONNX", t, (239, 68, 68) if t > 3.8 else (245, 158, 11))

        # Smoke plume detection over real rising smoke above electrical panel
        if t >= 0.8:
            a = ease_out_cubic((t - 0.8) / 0.5)
            conf = min(0.94, 0.79 + (t - 0.8) * 0.04)
            col = (239, 68, 68) if t >= 3.8 else (245, 158, 11)
            lbl = f"SMOKE & HEAT WATCH {conf:.2f} · #T1" if t >= 3.8 else f"SMOKE {conf:.2f} · #T1"
            draw_detection_box(d, (0.595 * W, 0.305 * H, 0.695 * W, 0.505 * H), lbl, col, a, t * 7.0)

        # Simultaneous General YOLO person detection on technician
        if t >= 1.3:
            a = ease_out_cubic((t - 1.3) / 0.45)
            draw_detection_box(d, (0.635 * W, 0.382 * H, 0.785 * W, 0.86 * H), "PERSON 0.96 · #T2", (16, 185, 129), a, t * 4.0, label_below=False)

        # Temporal persistence counter chip
        if t >= 1.5:
            dwell = min(3.0, (t - 1.5) * 1.15)
            draw_metric_chip(
                d,
                22,
                114,
                "TEMPORAL PERSISTENCE",
                f"{dwell:.1f}s / 3.0s {'TRIGGERED' if dwell >= 3.0 else 'VERIFYING'}",
                (239, 68, 68) if dwell >= 3.0 else (245, 158, 11),
            )

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.0,
            severity_label="CRITICAL",
            title="Early Smoke Hazard Detected",
            detail="Utility Room · Snapshot & 10s clip saved",
            accent=(239, 68, 68),
            y_top=250,
        )

        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_02_car_parking() -> Callable[[int], Image.Image]:
    base = load_scene("login/parking-monitoring.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_scan_sweep(d, t, end_t=1.4, color=(56, 189, 248))
        draw_camera_hud(d, "CAM-02 PARKING GATE", "YOLO26n · ZONE OCCUPANCY", t, (56, 189, 248))

        # Parking bay polygon over real covered bays
        zone_col = (245, 158, 11) if t >= 4.2 else (56, 189, 248)
        draw_polygon_zone(
            d,
            [(0.15, 0.48), (0.57, 0.48), (0.58, 0.65), (0.14, 0.67)],
            zone_col,
            "PARKING BAY ZONE A",
            fill_alpha=36,
        )

        cars = [
            (0.9, (0.174 * W, 0.505 * H, 0.366 * W, 0.654 * H), "CAR 0.95 · #T1"),
            (1.6, (0.292 * W, 0.495 * H, 0.454 * W, 0.632 * H), "CAR 0.93 · #T2"),
            (2.3, (0.388 * W, 0.498 * H, 0.506 * W, 0.618 * H), "CAR 0.92 · #T3"),
            (3.0, (0.478 * W, 0.516 * H, 0.562 * W, 0.608 * H), "CAR 0.89 · #T4"),
        ]
        count = 0
        for start_t, box, lbl in cars:
            if t >= start_t:
                count += 1
                a = ease_out_cubic((t - start_t) / 0.4)
                draw_detection_box(d, box, lbl, (14, 165, 233), a, t * 4.0)

        draw_metric_chip(
            d,
            22,
            114,
            "BAY OCCUPANCY",
            f"{count} / 4 Vehicles Tracked",
            (245, 158, 11) if count >= 4 else (56, 189, 248),
        )

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.2,
            severity_label="MEDIUM",
            title="Parking Zone Full (4/4 Bays)",
            detail="Main Gate · Occupancy threshold met",
            accent=(245, 158, 11),
            y_top=252,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_03_plate_zoom_capture() -> Callable[[int], Image.Image]:
    hd = load_scene_hd("login/parking-monitoring.webp")
    # Real white sedan front bumper / license plate area in parking-monitoring.webp
    plate_cx, plate_cy = 0.340, 0.602
    # Pre-render crisp magnified bumper crop for the capture inset card
    crop_box_hd = (
        int((plate_cx - 0.070) * hd.width),
        int((plate_cy - 0.046) * hd.height),
        int((plate_cx + 0.070) * hd.width),
        int((plate_cy + 0.046) * hd.height),
    )
    bumper_inset = hd.crop(crop_box_hd).resize((266, 94), Image.Resampling.LANCZOS)

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        # Phase 1 (0..2.1s): Zoomed in tightly on vehicle plate region (3.1x)
        # Phase 2 (2.1..4.7s): Smooth cubic zoom-out from 3.1x -> 1.0x revealing full vehicle & barrier
        # Phase 3 (4.7..8.0s): Full frame locked + Plate Capture Inset Card + Alert Dispatched
        if t < 2.1:
            zoom = 3.15
        elif t < 4.7:
            p = ease_in_out_cubic((t - 2.1) / 2.6)
            zoom = lerp(3.15, 1.0, p)
        else:
            zoom = 1.0

        frame = crop_zoom_frame(hd, plate_cx, plate_cy, zoom).convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_camera_hud(d, "CAM-02 GATE ANPR PREVIEW", f"ZOOM {zoom:.1f}x · PLATE CAPTURE", t, (56, 189, 248))

        # Map car & plate coordinates accurately as camera zooms out
        px1, py1 = map_norm_point_under_zoom(0.312, 0.580, plate_cx, plate_cy, zoom)
        px2, py2 = map_norm_point_under_zoom(0.365, 0.625, plate_cx, plate_cy, zoom)
        cx1, cy1 = map_norm_point_under_zoom(0.174, 0.505, plate_cx, plate_cy, zoom)
        cx2, cy2 = map_norm_point_under_zoom(0.368, 0.656, plate_cx, plate_cy, zoom)

        # Glowing plate lock reticle
        plate_col = (52, 211, 153) if t >= 2.0 else (56, 189, 248)
        plate_lbl = "PLATE CAPTURED · T 482 DKM" if t >= 2.0 else "LOCKING PLATE REGION..."
        draw_detection_box(d, (px1, py1, px2, py2), plate_lbl, plate_col, 1.0, t * 8.0)

        # Full vehicle box fades in as camera zooms out (sky-blue vehicle semantic palette)
        if t >= 2.7:
            a_car = ease_out_cubic((t - 2.7) / 0.8)
            draw_detection_box(d, (cx1, cy1, cx2, cy2), "VEHICLE 0.95 · #T1", (14, 165, 233), a_car, t * 4.0)

        # Crisp white camera shutter flash at capture moment (t = 1.95..2.30s)
        if 1.95 <= t <= 2.30:
            flash_p = 1.0 - abs(t - 2.08) / 0.22
            flash_a = int(clamp(flash_p) * 145)
            d.rectangle((0, 0, W, H), fill=(240, 249, 255, flash_a))

        # Magnified Plate Capture Inset Card slides in top-right after capture
        if t >= 2.35:
            p_card = ease_out_cubic((t - 2.35) / 0.5)
            cw, ch = 290, 158
            x_card = lerp(W + 24, W - cw - 22, p_card)
            y_card = 82

            # Leader line connecting plate box to capture card once zoomed out enough
            if t >= 3.2:
                la = int(190 * ease_out_cubic((t - 3.2) / 0.6))
                d.line([(px2, (py1 + py2) / 2), (x_card, y_card + 72)], fill=(56, 189, 248, la), width=2)

            draw_rounded_panel(
                d,
                (x_card, y_card, x_card + cw, y_card + ch),
                fill=(10, 17, 31, int(234 * p_card)),
                outline=(56, 189, 248, int(235 * p_card)),
                radius=12,
                width=2,
            )
            d.text((x_card + 12, y_card + 9), "CAPTURED PLATE CROP · ANPR PREVIEW", font=F_MICRO, fill=(56, 189, 248, int(255 * p_card)))

            # Paste zoomed bumper crop cleanly ON TOP of the overlay card so it is vivid & sharp
            ix, iy = int(x_card + 12), int(y_card + 26)
            if ix < W - 40:
                crop_rgba = bumper_inset.convert("RGBA")
                if p_card < 0.99:
                    alpha_band = crop_rgba.getchannel("A").point(lambda v: int(v * p_card))
                    crop_rgba.putalpha(alpha_band)
                ov.paste(crop_rgba, (ix, iy), crop_rgba)
                # Subtle cyan targeting bracket inside the crop + frame border
                d.rectangle((ix, iy, ix + 266, iy + 94), outline=(56, 189, 248, int(210 * p_card)), width=1)
                d.rectangle((ix + 82, iy + 32, ix + 188, iy + 70), outline=(52, 211, 153, int(235 * p_card)), width=2)

            # Synthetic demo license plate badge
            draw_rounded_panel(
                d,
                (x_card + 12, y_card + 126, x_card + 170, y_card + 150),
                fill=(248, 250, 252, int(245 * p_card)),
                outline=(15, 23, 42, int(220 * p_card)),
                radius=5,
                width=2,
            )
            d.text((x_card + 22, y_card + 131), "T 482 DKM", font=F_MED, fill=(15, 23, 42, int(255 * p_card)))
            d.text((x_card + 180, y_card + 132), "DEMO · 98%", font=F_MICRO, fill=(52, 211, 153, int(255 * p_card)))

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.8,
            severity_label="CAPTURED",
            title="Vehicle Entry Logged",
            detail="Synthetic demo plate T 482 DKM saved",
            accent=(56, 189, 248),
            y_top=256,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_04_entrance_line_crossing() -> Callable[[int], Image.Image]:
    base = load_scene("scenarios/entrance-monitoring.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_camera_hud(d, "CAM-04 MAIN ENTRANCE", "F05 VIRTUAL LINE CROSSING", t, (56, 189, 248))

        triggered = t >= 3.6
        line_col = (245, 158, 11) if triggered else (56, 189, 248)
        draw_virtual_line(d, (0.28, 0.72), (0.62, 0.56), line_col, "ENTRY LINE · DIR: IN", t, triggered=triggered)

        # Real pedestrians on left walkway + animated trajectory arc toward entrance
        if t >= 0.7:
            a = ease_out_cubic((t - 0.7) / 0.4)
            draw_detection_box(d, (0.128 * W, 0.608 * H, 0.156 * W, 0.712 * H), "PERSON 0.95 · #T1", (16, 185, 129), a, t * 5.0)
            draw_detection_box(d, (0.154 * W, 0.612 * H, 0.180 * W, 0.710 * H), "PERSON 0.93 · #T2", (16, 185, 129), a, t * 5.0, label_below=True)

        # Smooth trajectory preview moving across the virtual entry line
        if t >= 1.5:
            tp = ease_out_cubic((t - 1.5) / 2.6)
            pts = [
                (0.165 * W, 0.68 * H),
                (lerp(0.165, 0.34, tp) * W, lerp(0.68, 0.65, tp) * H),
                (lerp(0.165, 0.52, tp) * W, lerp(0.68, 0.61, tp) * H),
            ]
            d.line(pts, fill=(52, 211, 153, 210), width=3)
            ex, ey = pts[-1]
            d.ellipse((ex - 5, ey - 5, ex + 5, ey + 5), fill=(245, 158, 11, 255) if triggered else (52, 211, 153, 255))

        draw_metric_chip(d, 22, 114, "LINE CROSSINGS (IN)", "2 Tracked Entries" if triggered else "0 Entries", line_col)

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.1,
            severity_label="INFO",
            title="Entrance Virtual Line Crossed",
            detail="Main Lobby · 2 distinct tracks (IN)",
            accent=(56, 189, 248),
            y_top=250,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_05_warehouse_forklift() -> Callable[[int], Image.Image]:
    base = load_scene("login/warehouse-monitoring.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_scan_sweep(d, t, end_t=1.5, color=(239, 68, 68))
        draw_camera_hud(d, "CAM-05 WAREHOUSE AISLE 3", "RESTRICTED ZONE + PROXIMITY", t, (239, 68, 68) if t >= 3.2 else (56, 189, 248))

        intrusion = t >= 2.8
        z_col = (239, 68, 68) if intrusion else (56, 189, 248)
        draw_polygon_zone(
            d,
            [(0.45, 0.63), (0.64, 0.63), (0.76, 0.72), (0.31, 0.72)],
            z_col,
            "RESTRICTED FORKLIFT AISLE",
            fill_alpha=52 if intrusion else 32,
        )

        # Real worker & forklift down the aisle
        if t >= 1.0:
            a = ease_out_cubic((t - 1.0) / 0.45)
            draw_detection_box(d, (0.514 * W, 0.612 * H, 0.546 * W, 0.672 * H), "PERSON 0.93 · #T1", (16, 185, 129), a, t * 5.0)
        if t >= 1.5:
            a = ease_out_cubic((t - 1.5) / 0.45)
            draw_detection_box(d, (0.586 * W, 0.602 * H, 0.636 * W, 0.680 * H), "FORKLIFT 0.91 · #T2", (245, 158, 11), a, t * 6.0)

        # Image-space proximity connector line between worker and forklift
        if t >= 2.4:
            pa = int(235 * ease_out_cubic((t - 2.4) / 0.4))
            p1 = (0.546 * W, 0.642 * H)
            p2 = (0.586 * W, 0.642 * H)
            d.line([p1, p2], fill=(239, 68, 68, pa), width=3)
            d.text((0.530 * W, 0.578 * H), "PROXIMITY ALERT", font=F_MICRO, fill=(239, 68, 68, pa))

        draw_metric_chip(d, 22, 114, "ZONE STATUS", "RESTRICTED ENTRY" if intrusion else "MONITORING", z_col)

        draw_alert_dispatch_card(
            d,
            t,
            start_t=3.8,
            severity_label="HIGH",
            title="Worker & Forklift in Restricted Zone",
            detail="Warehouse Aisle 3 · Proximity rule fired",
            accent=(239, 68, 68),
            y_top=250,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_06_retail_dwell() -> Callable[[int], Image.Image]:
    base = load_scene("login/retail-monitoring.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_camera_hud(d, "CAM-06 RETAIL AISLE", "F05 DWELL TIME & TRACK COUNT", t, (245, 158, 11) if t >= 3.8 else (16, 185, 129))

        dwell_sec = min(15, int(t * 2.6))
        exceeded = dwell_sec >= 10
        z_col = (245, 158, 11) if exceeded else (56, 189, 248)
        draw_polygon_zone(
            d,
            [(0.76, 0.46), (0.91, 0.46), (0.92, 0.69), (0.74, 0.69)],
            z_col,
            "MONITORED AISLE ZONE",
            fill_alpha=44,
        )

        # Real shoppers in right aisle
        shoppers = [
            (0.6, (0.798 * W, 0.466 * H, 0.842 * W, 0.656 * H), "PERSON 0.95 · #T1"),
            (1.1, (0.836 * W, 0.484 * H, 0.858 * W, 0.628 * H), "PERSON 0.91 · #T2"),
            (1.6, (0.852 * W, 0.470 * H, 0.892 * W, 0.658 * H), "PERSON 0.94 · #T3"),
        ]
        for st, box, lbl in shoppers:
            if t >= st:
                a = ease_out_cubic((t - st) / 0.4)
                draw_detection_box(d, box, lbl, (16, 185, 129), a, t * 4.5, label_below=(lbl.endswith("#T2")))

        draw_metric_chip(d, 22, 114, "ZONE DWELL TIMER", f"00:{dwell_sec:02d} / 00:10  ·  3 Tracks", z_col)

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.1,
            severity_label="MEDIUM",
            title="Extended Dwell Threshold Met",
            detail="Retail Aisle · 3 distinct tracks logged",
            accent=(245, 158, 11),
            y_top=250,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_07_industrial_safety() -> Callable[[int], Image.Image]:
    base = load_scene("login/industrial-safety.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_scan_sweep(d, t, end_t=1.5, color=(16, 185, 129))
        draw_camera_hud(d, "CAM-07 PLANT FLOOR", "DUAL MODEL · WALKWAY & HAZARD WATCH", t, (16, 185, 129))

        # Safe walkway polygon following real yellow floor lines
        draw_polygon_zone(
            d,
            [(0.74, 0.63), (0.91, 0.63), (0.86, 0.72), (0.64, 0.72)],
            (16, 185, 129),
            "MARKED SAFE WALKWAY",
            fill_alpha=36,
        )
        # Machinery hazard perimeter on left
        mach_alert = t >= 3.5
        draw_polygon_zone(
            d,
            [(0.04, 0.50), (0.48, 0.54), (0.45, 0.72), (0.04, 0.72)],
            (245, 158, 11) if mach_alert else (56, 189, 248),
            "ACTIVE MACHINERY ZONE",
            fill_alpha=38 if mach_alert else 24,
        )

        # Real workers walking down the right aisle
        if t >= 0.9:
            a = ease_out_cubic((t - 0.9) / 0.45)
            draw_detection_box(d, (0.860 * W, 0.568 * H, 0.886 * W, 0.664 * H), "PERSON 0.94 · #T1", (16, 185, 129), a, t * 4.0)
            draw_detection_box(d, (0.883 * W, 0.570 * H, 0.905 * W, 0.664 * H), "PERSON 0.93 · #T2", (16, 185, 129), a, t * 4.0, label_below=True)

        draw_metric_chip(d, 22, 114, "FIRE / SMOKE ONNX", "CLEAR · 10.8 FPS CPU", (16, 185, 129))

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.2,
            severity_label="SAFETY",
            title="Plant Floor Shift Activity Logged",
            detail="2 personnel verified in walkway · Smoke clear",
            accent=(16, 185, 129),
            y_top=250,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_08_transit_bus_crowd() -> Callable[[int], Image.Image]:
    base = load_scene("login/transport-terminal.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_camera_hud(d, "CAM-08 TRANSIT CONCOURSE", "MULTI-CLASS BUS & CROWD COUNT", t, (56, 189, 248))

        # Real buses and commuters
        detections = [
            (0.6, (0.125 * W, 0.542 * H, 0.382 * W, 0.662 * H), "BUS 0.94 · #T1", (56, 189, 248)),
            (1.1, (0.470 * W, 0.548 * H, 0.562 * W, 0.658 * H), "BUS 0.96 · #T2", (56, 189, 248)),
            (1.7, (0.506 * W, 0.594 * H, 0.548 * W, 0.672 * H), "PERSON · #T3", (16, 185, 129)),
            (2.1, (0.546 * W, 0.596 * H, 0.590 * W, 0.672 * H), "PERSON · #T4", (16, 185, 129)),
            (2.5, (0.738 * W, 0.598 * H, 0.770 * W, 0.700 * H), "PERSON · #T5", (16, 185, 129)),
            (2.9, (0.766 * W, 0.598 * H, 0.794 * W, 0.695 * H), "PERSON · #T6", (16, 185, 129)),
            (3.3, (0.812 * W, 0.598 * H, 0.858 * W, 0.696 * H), "PERSON · #T7", (16, 185, 129)),
        ]
        buses = 0
        people = 0
        for st, box, lbl, col in detections:
            if t >= st:
                if "BUS" in lbl:
                    buses += 1
                else:
                    people += 1
                a = ease_out_cubic((t - st) / 0.35)
                draw_detection_box(d, box, lbl, col, a, t * 4.5, label_below=("T4" in lbl or "T6" in lbl))

        draw_metric_chip(d, 22, 114, "LIVE PLATFORM COUNT", f"Buses: {buses}  ·  People: {people}", (56, 189, 248))

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.3,
            severity_label="TRAFFIC",
            title="Platform Peak Activity Logged",
            detail="Terminal Bay 2 · 2 buses, 5 commuters",
            accent=(56, 189, 248),
            y_top=250,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_09_home_perimeter() -> Callable[[int], Image.Image]:
    base = load_scene("login/home-monitoring.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_scan_sweep(d, t, end_t=1.8, color=(129, 140, 248))
        draw_camera_hud(d, "CAM-09 HOME DRIVEWAY", "NIGHT SCHEDULE · PERIMETER ZONE", t, (129, 140, 248))

        triggered = t >= 3.2
        p_col = (245, 158, 11) if triggered else (129, 140, 248)
        draw_polygon_zone(
            d,
            [(0.28, 0.62), (0.82, 0.60), (0.90, 0.72), (0.16, 0.72)],
            p_col,
            "DRIVEWAY PERIMETER ZONE",
            fill_alpha=44 if triggered else 28,
        )
        draw_virtual_line(d, (0.48, 0.64), (0.66, 0.64), p_col, "PORCH ENTRY LINE", t, triggered=triggered)

        # Highlight porch entrance detection focus
        if t >= 1.6:
            a = ease_out_cubic((t - 1.6) / 0.5)
            draw_detection_box(d, (0.515 * W, 0.515 * H, 0.615 * W, 0.695 * H), "ENTRY MONITOR · ACTIVE", p_col, a, t * 5.0)

        draw_metric_chip(d, 22, 114, "SCHEDULE RULE", "EVENING ARMED · 18:00–06:00", p_col)

        draw_alert_dispatch_card(
            d,
            t,
            start_t=4.0,
            severity_label="PERIMETER",
            title="Porch Perimeter Rule Active",
            detail="Home Driveway · Local snapshot ready",
            accent=(129, 140, 248),
            y_top=250,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


def make_video_10_operator_dispatch() -> Callable[[int], Image.Image]:
    base = load_scene("login/security-operations.webp")

    def render(frame_idx: int) -> Image.Image:
        t = frame_idx / FPS
        frame = base.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        draw_camera_hud(d, "AI-PRIORITY WALL", "F04 PRIORITY RANKING · F10 CASE READY", t, (52, 211, 153))

        # Highlight curved monitoring wall tiles right over the actual screens in the photo
        tiles = [
            (0.6, (0.11 * W, 0.21 * H, 0.31 * W, 0.42 * H), "CAM-01 · SMOKE PRIORITY 96", (239, 68, 68)),
            (1.3, (0.315 * W, 0.23 * H, 0.50 * W, 0.43 * H), "CAM-04 · ENTRY LINE · OK", (56, 189, 248)),
            (1.9, (0.505 * W, 0.23 * H, 0.685 * W, 0.43 * H), "CAM-02 · PARKING BAY 4/4", (245, 158, 11)),
            (2.5, (0.69 * W, 0.21 * H, 0.89 * W, 0.42 * H), "CAM-07 · PLANT FLOOR · OK", (16, 185, 129)),
        ]
        for st, box, lbl, col in tiles:
            if t >= st:
                a = ease_out_cubic((t - st) / 0.45)
                draw_detection_box(d, box, lbl, col, a, t * 5.0)

        draw_metric_chip(d, 22, 114, "HUMAN-IN-THE-LOOP", "MODEL_PROPOSED -> OPERATOR REVIEW", (52, 211, 153))

        draw_alert_dispatch_card(
            d,
            t,
            start_t=3.7,
            severity_label="PRIORITY #1",
            title="Routed to Operator Desk",
            detail="Evidence & clip linked to Case Queue",
            accent=(52, 211, 153),
            y_top=254,
        )
        return Image.alpha_composite(frame, ov).convert("RGB")

    return render


@dataclass(frozen=True)
class VideoSpec:
    filename: str
    builder: Callable[[], Callable[[int], Image.Image]]


SPECS: list[VideoSpec] = [
    VideoSpec("01-fire-smoke-alert.mp4", make_video_01_fire_smoke),
    VideoSpec("02-car-parking-bay.mp4", make_video_02_car_parking),
    VideoSpec("03-plate-zoom-capture.mp4", make_video_03_plate_zoom_capture),
    VideoSpec("04-entrance-line-crossing.mp4", make_video_04_entrance_line_crossing),
    VideoSpec("05-warehouse-forklift-zone.mp4", make_video_05_warehouse_forklift),
    VideoSpec("06-retail-dwell-counter.mp4", make_video_06_retail_dwell),
    VideoSpec("07-industrial-safety-walkway.mp4", make_video_07_industrial_safety),
    VideoSpec("08-transit-bus-crowd-count.mp4", make_video_08_transit_bus_crowd),
    VideoSpec("09-home-perimeter-night.mp4", make_video_09_home_perimeter),
    VideoSpec("10-operator-alert-dispatch.mp4", make_video_10_operator_dispatch),
]


def encode_video(out_path: Path, render_frame: Callable[[int], Image.Image]) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for i in range(TOTAL_FRAMES):
            rgb = render_frame(i)
            proc.stdin.write(np.asarray(rgb, dtype=np.uint8).tobytes())
    finally:
        proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg exited with status {rc} while writing {out_path}")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    for idx, spec in enumerate(SPECS, start=1):
        out_path = OUT_DIR / spec.filename
        renderer = spec.builder()
        encode_video(out_path, renderer)
        size = out_path.stat().st_size
        total_bytes += size
        print(f"[{idx:02d}/{len(SPECS)}] {spec.filename} -> {size / 1024:.1f} KiB ({DURATION_SEC:.0f}s @ {W}x{H})")
    print(f"Done: {len(SPECS)} videos generated, total {total_bytes / (1024 * 1024):.2f} MiB")


if __name__ == "__main__":
    main()
