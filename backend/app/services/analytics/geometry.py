"""F05 deterministic camera-relative geometry validation, spatial membership, and line crossing utilities.

Coordinate & Boundary Conventions
---------------------------------
* All coordinates are normalized camera-image coordinates: ``x in [0.0, 1.0]`` (left -> right),
  ``y in [0.0, 1.0]`` (top -> bottom).
* Polygons require 3..64 vertices, no duplicate consecutive points, no zero-length edges,
  non-zero shoelace area (>= 1e-5), and no self-intersections.
* Boundary convention: **boundary-inclusive**. A point lying on a polygon edge or vertex
  (within ``BOUNDARY_EPS = 1e-9``) is considered INSIDE.
* Directed virtual line ``A -> B``: signed perpendicular distance is
  ``d(P) = ((Bx - Ax)*(Py - Ay) - (By - Ay)*(Px - Ax)) / |B - A|``.
  Side A is ``d < 0`` and Side B is ``d > 0``. Crossing from Side A to Side B is ``A_TO_B``;
  crossing from Side B to Side A is ``B_TO_A``. A crossing is emitted ONLY when the finite
  trajectory segment ``P1 -> P2`` intersects the finite line segment ``A -> B`` AND both
  endpoints lie outside the configured dead-band (or establish clear side transition).
* Movement direction is strictly **image-relative** (never compass bearing or physical speed).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

GEOMETRY_SCHEMA_VERSION = "vimas.f05.geometry.v1"
MIN_POLYGON_VERTICES = 3
MAX_POLYGON_VERTICES = 64
MIN_EDGE_LENGTH = 1e-4
MIN_LINE_LENGTH = 1e-3
MIN_POLYGON_AREA = 1e-5
BOUNDARY_EPS = 1e-9


class GeometryType(StrEnum):
    POLYGON = "POLYGON"
    LINE = "LINE"


class LineDirectionPolicy(StrEnum):
    A_TO_B = "A_TO_B"
    B_TO_A = "B_TO_A"
    BOTH = "BOTH"


class AnchorPointPolicy(StrEnum):
    BOTTOM_CENTER = "bottom_center"
    CENTROID = "centroid"


class GeometryValidationError(ValueError):
    """Raised when normalized camera-relative geometry violates invariants."""


Point = tuple[float, float]


def _validate_point(raw: Any, index: int) -> Point:
    if isinstance(raw, dict):
        if "x" not in raw or "y" not in raw:
            raise GeometryValidationError(f"Point {index} must contain 'x' and 'y'.")
        rx, ry = raw["x"], raw["y"]
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        rx, ry = raw[0], raw[1]
    else:
        raise GeometryValidationError(f"Point {index} must be [x, y] or {{x, y}}.")

    try:
        x = float(rx)
        y = float(ry)
    except (TypeError, ValueError) as exc:
        raise GeometryValidationError(f"Point {index} coordinates must be numeric.") from exc

    if not (math.isfinite(x) and math.isfinite(y)):
        raise GeometryValidationError(f"Point {index} coordinates must be finite numbers.")
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise GeometryValidationError(
            f"Point {index} ({x}, {y}) is outside normalized [0.0, 1.0] image bounds."
        )
    return (round(x, 6), round(y, 6))


def _dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(p: Point, a: Point, b: Point, eps: float = BOUNDARY_EPS) -> bool:
    if abs(_cross(a, b, p)) > eps * max(1.0, _dist(a, b)):
        return False
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def segments_intersect(a1: Point, a2: Point, b1: Point, b2: Point, eps: float = BOUNDARY_EPS) -> bool:
    """Return True iff finite closed segments a1-a2 and b1-b2 intersect (including touching/collinear overlap)."""
    d1 = _cross(b1, b2, a1)
    d2 = _cross(b1, b2, a2)
    d3 = _cross(a1, a2, b1)
    d4 = _cross(a1, a2, b2)

    if ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and (
        (d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps)
    ):
        return True

    if abs(d1) <= eps and _on_segment(a1, b1, b2, eps):
        return True
    if abs(d2) <= eps and _on_segment(a2, b1, b2, eps):
        return True
    if abs(d3) <= eps and _on_segment(b1, a1, a2, eps):
        return True
    if abs(d4) <= eps and _on_segment(b2, a1, a2, eps):
        return True
    return False


def polygon_area(points: Sequence[Point]) -> float:
    """Compute unsigned shoelace area of a simple polygon."""
    n = len(points)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def polygon_is_self_intersecting(points: Sequence[Point]) -> bool:
    """Return True if any two non-adjacent edges intersect or adjacent edges fold back collinearly."""
    n = len(points)
    if n < 3:
        return True
    # Check adjacent edges for 180-degree collinear fold-back
    for i in range(n):
        prev_p = points[(i - 1) % n]
        cur_p = points[i]
        next_p = points[(i + 1) % n]
        if abs(_cross(prev_p, cur_p, next_p)) <= BOUNDARY_EPS:
            # Dot product negative means edge folds back onto previous edge
            v1x, v1y = cur_p[0] - prev_p[0], cur_p[1] - prev_p[1]
            v2x, v2y = next_p[0] - cur_p[0], next_p[1] - cur_p[1]
            if (v1x * v2x + v1y * v2y) < -BOUNDARY_EPS:
                return True

    for i in range(n):
        a1 = points[i]
        a2 = points[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # adjacent via wrap-around
            b1 = points[j]
            b2 = points[(j + 1) % n]
            if segments_intersect(a1, a2, b1, b2):
                return True
    return False


def validate_polygon_geometry(raw_points: Sequence[Any]) -> dict[str, Any]:
    """Validate and normalize a closed polygon geometry payload."""
    if not isinstance(raw_points, (list, tuple)):
        raise GeometryValidationError("Polygon geometry requires a list of normalized points.")
    if len(raw_points) < MIN_POLYGON_VERTICES:
        raise GeometryValidationError(
            f"Polygon must have at least {MIN_POLYGON_VERTICES} vertices."
        )
    if len(raw_points) > MAX_POLYGON_VERTICES:
        raise GeometryValidationError(
            f"Polygon cannot exceed {MAX_POLYGON_VERTICES} vertices."
        )

    pts = [_validate_point(p, idx) for idx, p in enumerate(raw_points)]

    # Reject duplicate consecutive vertices (including closing edge wrap-around) and zero-length edges
    n = len(pts)
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        if _dist(a, b) < MIN_EDGE_LENGTH:
            raise GeometryValidationError(
                f"Polygon edge {i}->{((i + 1) % n)} is too short or has duplicate consecutive vertices."
            )

    area = polygon_area(pts)
    if area < MIN_POLYGON_AREA:
        raise GeometryValidationError(
            f"Polygon area ({area:.6f}) is too small or collinear; draw a non-degenerate region."
        )

    if polygon_is_self_intersecting(pts):
        raise GeometryValidationError(
            "Self-intersecting polygons are rejected; edges must not cross each other."
        )

    return {
        "schema_version": GEOMETRY_SCHEMA_VERSION,
        "type": GeometryType.POLYGON.value,
        "points": [[x, y] for x, y in pts],
        "area_normalized": round(area, 6),
        "boundary_inclusive": True,
    }


def validate_line_geometry(
    raw_points: Sequence[Any],
    *,
    side_a_label: str | None = None,
    side_b_label: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize a directed virtual line with exactly 2 distinct endpoints."""
    if not isinstance(raw_points, (list, tuple)) or len(raw_points) != 2:
        raise GeometryValidationError("Virtual line geometry requires exactly 2 endpoints [A, B].")
    a = _validate_point(raw_points[0], 0)
    b = _validate_point(raw_points[1], 1)
    length = _dist(a, b)
    if length < MIN_LINE_LENGTH:
        raise GeometryValidationError(
            "Virtual line endpoints must be distinct with normalized length >= 0.001."
        )
    label_a = (side_a_label or "Side A").strip()[:48] or "Side A"
    label_b = (side_b_label or "Side B").strip()[:48] or "Side B"
    return {
        "schema_version": GEOMETRY_SCHEMA_VERSION,
        "type": GeometryType.LINE.value,
        "points": [[a[0], a[1]], [b[0], b[1]]],
        "length_normalized": round(length, 6),
        "side_a_label": label_a,
        "side_b_label": label_b,
    }


def validate_region_geometry(geometry_type: str | GeometryType, geometry_json: dict[str, Any]) -> dict[str, Any]:
    gtype = GeometryType(str(geometry_type).upper())
    if not isinstance(geometry_json, dict):
        raise GeometryValidationError("geometry_json must be an object containing normalized points.")
    points = geometry_json.get("points")
    if gtype == GeometryType.POLYGON:
        return validate_polygon_geometry(points)
    return validate_line_geometry(
        points,
        side_a_label=geometry_json.get("side_a_label"),
        side_b_label=geometry_json.get("side_b_label"),
    )


def point_in_polygon(point: Point, polygon: Sequence[Point]) -> bool:
    """Boundary-inclusive point-in-polygon check (edge/vertex => True, else even-odd ray cast)."""
    n = len(polygon)
    if n < 3:
        return False
    px, py = point
    # 1. Explicit boundary check (edges & vertices are consistently INSIDE)
    for i in range(n):
        if _on_segment(point, polygon[i], polygon[(i + 1) % n], BOUNDARY_EPS):
            return True

    # 2. Standard ray casting along +x
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > py) != (yj > py):
            x_intersect = (xj - xi) * (py - yi) / (yj - yi) + xi
            if px < x_intersect:
                inside = not inside
        j = i
    return inside


def signed_distance_to_line(point: Point, line_a: Point, line_b: Point) -> float:
    """Signed perpendicular distance from ``point`` to directed line ``A -> B``.

    Negative values lie on Side A; positive values lie on Side B.
    """
    length = _dist(line_a, line_b)
    if length <= BOUNDARY_EPS:
        return 0.0
    return _cross(line_a, line_b, point) / length


@dataclass(frozen=True, slots=True)
class LineCrossingResult:
    crossed: bool
    direction: str | None  # "A_TO_B" | "B_TO_A" | None
    signed_dist_before: float
    signed_dist_after: float


def evaluate_line_crossing(
    prev_point: Point,
    curr_point: Point,
    line_a: Point,
    line_b: Point,
    *,
    dead_band: float = 0.005,
    min_step_distance: float = 0.002,
) -> LineCrossingResult:
    """Determine whether trajectory segment ``prev_point -> curr_point`` genuinely crosses finite line ``A -> B``."""
    d_before = signed_distance_to_line(prev_point, line_a, line_b)
    d_after = signed_distance_to_line(curr_point, line_a, line_b)

    if _dist(prev_point, curr_point) < min_step_distance:
        return LineCrossingResult(False, None, d_before, d_after)

    # Reject jitter where either side fails to clear dead-band on opposite sides
    if abs(d_before) < dead_band or abs(d_after) < dead_band:
        return LineCrossingResult(False, None, d_before, d_after)

    if (d_before < 0.0 and d_after > 0.0):
        direction = LineDirectionPolicy.A_TO_B.value
    elif (d_before > 0.0 and d_after < 0.0):
        direction = LineDirectionPolicy.B_TO_A.value
    else:
        return LineCrossingResult(False, None, d_before, d_after)

    # Must intersect the FINITE line segment A -> B (not its infinite extension!)
    if not segments_intersect(prev_point, curr_point, line_a, line_b):
        return LineCrossingResult(False, None, d_before, d_after)

    return LineCrossingResult(True, direction, d_before, d_after)


def extract_anchor_point(
    bbox_x1: float,
    bbox_y1: float,
    bbox_x2: float,
    bbox_y2: float,
    *,
    policy: AnchorPointPolicy | str = AnchorPointPolicy.BOTTOM_CENTER,
) -> Point:
    """Extract deterministic anchor point from normalized [0, 1] bounding box.

    ``bottom_center`` (default) uses ``((x1 + x2) / 2, y2)`` for ground-plane-like person/vehicle
    membership; ``centroid`` uses ``((x1 + x2) / 2, (y1 + y2) / 2)``.
    """
    pol = AnchorPointPolicy(str(policy))
    cx = max(0.0, min(1.0, (float(bbox_x1) + float(bbox_x2)) * 0.5))
    if pol == AnchorPointPolicy.BOTTOM_CENTER:
        cy = max(0.0, min(1.0, float(bbox_y2)))
    else:
        cy = max(0.0, min(1.0, (float(bbox_y1) + float(bbox_y2)) * 0.5))
    return (round(cx, 6), round(cy, 6))


def compute_image_relative_direction(
    points: Sequence[Point],
    *,
    min_displacement: float = 0.025,
    min_straightness: float = 0.55,
) -> dict[str, Any]:
    """Compute bounded image-relative movement direction from a sequence of valid track anchors.

    Explicitly reports ``coordinate_frame = "image_relative"`` — never claims geographic
    compass direction or physical speed without camera calibration.
    """
    if len(points) < 2:
        return {"available": False, "direction": None, "coordinate_frame": "image_relative", "displacement": 0.0}

    start = points[0]
    end = points[-1]
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    net = math.hypot(dx, dy)
    if net < min_displacement:
        return {
            "available": False,
            "direction": None,
            "coordinate_frame": "image_relative",
            "displacement": round(net, 5),
        }

    path_len = sum(_dist(points[i], points[i + 1]) for i in range(len(points) - 1))
    straightness = (net / path_len) if path_len > BOUNDARY_EPS else 0.0
    if straightness < min_straightness:
        return {
            "available": False,
            "direction": None,
            "coordinate_frame": "image_relative",
            "displacement": round(net, 5),
            "straightness": round(straightness, 3),
        }

    # Image coordinates: +x = right, +y = down
    angle_deg = math.degrees(math.atan2(dy, dx))  # -180..180
    sectors = [
        (-22.5, 22.5, "right"),
        (22.5, 67.5, "down_right"),
        (67.5, 112.5, "down"),
        (112.5, 157.5, "down_left"),
        (-157.5, -112.5, "up_left"),
        (-112.5, -67.5, "up"),
        (-67.5, -22.5, "up_right"),
    ]
    direction = "left"
    for low, high, label in sectors:
        if low <= angle_deg < high:
            direction = label
            break

    return {
        "available": True,
        "direction": direction,
        "coordinate_frame": "image_relative",
        "dx": round(dx, 5),
        "dy": round(dy, 5),
        "displacement": round(net, 5),
        "straightness": round(straightness, 3),
    }


def display_to_normalized(
    client_x: float,
    client_y: float,
    container_width: float,
    container_height: float,
    image_width: float,
    image_height: float,
) -> Point | None:
    """Map display coordinates inside an ``object-fit: contain`` container to normalized [0, 1] image coords.

    Returns ``None`` if the pointer lands inside letterbox padding outside the rendered image.
    """
    if container_width <= 0 or container_height <= 0 or image_width <= 0 or image_height <= 0:
        return None
    scale = min(container_width / image_width, container_height / image_height)
    rendered_w = image_width * scale
    rendered_h = image_height * scale
    offset_x = (container_width - rendered_w) * 0.5
    offset_y = (container_height - rendered_h) * 0.5
    rel_x = (client_x - offset_x) / rendered_w
    rel_y = (client_y - offset_y) / rendered_h
    if not (0.0 <= rel_x <= 1.0 and 0.0 <= rel_y <= 1.0):
        return None
    return (round(rel_x, 6), round(rel_y, 6))
