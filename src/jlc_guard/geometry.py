"""Copper and board geometry in PCB coordinates (mil)."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterator

from .models import BoardOutlineSegment, Pad, Track
from .parser import COPPER_LAYER_IDS

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]


def _point_distance(point: Point, start: Point, end: Point) -> float:
    delta_x, delta_y = end[0] - start[0], end[1] - start[1]
    length_sq = delta_x ** 2 + delta_y ** 2
    if not length_sq:
        return math.dist(point, start)
    offset_x, offset_y = point[0] - start[0], point[1] - start[1]
    projection = (offset_x * delta_x + offset_y * delta_y) / length_sq
    fraction = min(1.0, max(0.0, projection))
    return math.hypot(offset_x - fraction * delta_x, offset_y - fraction * delta_y)


def _side(start: Point, end: Point, point: Point) -> float:
    return (end[0] - start[0]) * (point[1] - start[1]) - (end[1] - start[1]) * (point[0] - start[0])


def segment_distance(start: Point, end: Point, other_start: Point, other_end: Point) -> float:
    if (_side(start, end, other_start) * _side(start, end, other_end) < 0
            and _side(other_start, other_end, start) * _side(other_start, other_end, end) < 0):
        return 0.0
    return min(_point_distance(start, other_start, other_end), _point_distance(end, other_start, other_end),
               _point_distance(other_start, start, end), _point_distance(other_end, start, end))


def _pad_distance(start: Point, end: Point, pad: Pad) -> float:
    """Reduce a rotated rounded rectangle to its inset box plus a corner radius."""
    angle = math.radians(pad.angle_deg)
    cosine, sine = math.cos(angle), math.sin(angle)

    def local(point: Point) -> Point:
        delta_x, delta_y = point[0] - pad.center_x, point[1] - pad.center_y
        return delta_x * cosine + delta_y * sine, delta_y * cosine - delta_x * sine

    start, end = local(start), local(end)
    half_width, half_height = pad.width_mil / 2, pad.height_mil / 2
    radius = min(half_width, half_height)
    if pad.pad_type in {"RECT", "ROUNDRECT", "RECTANGLE"} or pad.radius_mil > 0:
        radius = min(radius, max(0.0, pad.radius_mil))
    half_width -= radius
    half_height -= radius
    if not half_width or not half_height:
        distance = segment_distance(start, end, (-half_width, -half_height), (half_width, half_height))
    else:
        if any(abs(point[0]) <= half_width and abs(point[1]) <= half_height for point in (start, end)):
            return 0.0
        corners = [(-half_width, -half_height), (half_width, -half_height),
                   (half_width, half_height), (-half_width, half_height)]
        distance = min(segment_distance(start, end, corners[index - 1], corner)
                       for index, corner in enumerate(corners))
    return max(0.0, distance - radius)


def _bounds(item: Track | Pad, margin: float = 0.0) -> Bounds:
    if isinstance(item, Pad):
        extent = math.hypot(item.width_mil, item.height_mil) / 2
        return item.center_x - extent, item.center_y - extent, item.center_x + extent, item.center_y + extent
    extent = item.width_mil / 2 + margin
    return (min(item.start_x, item.end_x) - extent, min(item.start_y, item.end_y) - extent,
            max(item.start_x, item.end_x) + extent, max(item.start_y, item.end_y) + extent)


class _BoundsTree:
    """Median-split spatial index, with bounded storage even for long diagonal tracks."""

    def __init__(self, entries: list[tuple[Bounds, int]]) -> None:
        left, bottom, right, top = zip(*(bounds for bounds, _ in entries))
        self.bounds = min(left), min(bottom), max(right), max(top)
        self.children: list[_BoundsTree] = []
        self.entries: list[tuple[Bounds, int]] = []
        if len(entries) <= 8:
            self.entries = entries
        else:
            axis = 0 if self.bounds[2] - self.bounds[0] > self.bounds[3] - self.bounds[1] else 1
            entries.sort(key=lambda entry: entry[0][axis] + entry[0][axis + 2])
            middle = len(entries) // 2
            self.children = [_BoundsTree(entries[:middle]), _BoundsTree(entries[middle:])]

    def query(self, box: Bounds) -> Iterator[int]:
        def intersects(other: Bounds) -> bool:
            return box[0] <= other[2] and box[1] <= other[3] and box[2] >= other[0] and box[3] >= other[1]

        if intersects(self.bounds):
            for bounds, index in self.entries:
                if intersects(bounds):
                    yield index
            for child in self.children:
                yield from child.query(box)


def clearance_violations(
    tracks: list[Track], pads: list[Pad], limit: float,
) -> Iterator[tuple[Track, Track | Pad, float]]:
    routed = [track for track in tracks if track.has_geometry and track.net_name.strip()
              and track.layer in COPPER_LAYER_IDS and track.width_mil > 0]
    if not routed:
        return
    objects: list[Track | Pad] = [*routed]
    objects.extend(pad for pad in pads if pad.net_name.strip() and pad.width_mil > 0 and pad.height_mil > 0)
    tree = _BoundsTree([(_bounds(item), index) for index, item in enumerate(objects)])
    for index, track in enumerate(routed):
        start, end = (track.start_x, track.start_y), (track.end_x, track.end_y)
        for other_index in tree.query(_bounds(track, limit)):
            if other_index <= index:
                continue
            other = objects[other_index]
            if other.pcb_group != track.pcb_group or other.net_name == track.net_name:
                continue
            if isinstance(other, Track):
                if other.layer != track.layer:
                    continue
                distance = segment_distance(start, end, (other.start_x, other.start_y), (other.end_x, other.end_y))
                gap = distance - (track.width_mil + other.width_mil) / 2
            else:
                if other.layer_id not in (track.layer, 11, 12) and other.hole_width_mil <= 0:
                    continue
                gap = _pad_distance(start, end, other) - track.width_mil / 2
            if gap < limit - 1e-9:
                yield track, other, gap


def has_closed_contour(segments: list[BoardOutlineSegment], tolerance: float = 2.0) -> bool:
    """Find a nonzero-area cycle, independent of primitive ordering and direction."""
    edges = [((seg.start_x, seg.start_y), (seg.end_x, seg.end_y), seg.sweep_deg) for seg in segments]
    counts = Counter(point for start, end, _ in edges for point in (start, end))
    endpoints = [point for point, count in counts.items() if count == 1]
    snapped: dict[Point, Point] = {}
    for point in endpoints:
        if point in snapped:
            continue
        nearby = (other for other in endpoints if other != point and other not in snapped
                  and math.dist(point, other) <= tolerance)
        nearest = min(nearby, key=lambda other: math.dist(point, other), default=None)
        if nearest is not None:
            snapped[point] = snapped[nearest] = nearest

    adjacency: dict[Point, list[tuple[Point, float]]] = defaultdict(list)
    for start, end, sweep in edges:
        start, end = snapped.get(start, start), snapped.get(end, end)
        if start == end:
            continue
        twice_area = start[0] * end[1] - start[1] * end[0]
        if 0 < abs(sweep) < 360:
            angle = math.radians(sweep)
            radius = math.dist(start, end) / (2 * math.sin(angle / 2))
            twice_area += radius ** 2 * (angle - math.sin(angle))
        adjacency[start].append((end, twice_area))
        adjacency[end].append((start, -twice_area))

    area_to: dict[Point, float] = {}
    for root in adjacency:
        if root in area_to:
            continue
        area_to[root] = 0.0
        stack = [root]
        while stack:
            point = stack.pop()
            for neighbor, contribution in adjacency[point]:
                area = area_to[point] + contribution
                if neighbor not in area_to:
                    area_to[neighbor] = area
                    stack.append(neighbor)
                elif abs(area_to[neighbor] - area) > 1e-6:
                    return True
    return False
