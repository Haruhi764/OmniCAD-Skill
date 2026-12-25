"""Exact narrow phase for finite 2-D witnesses and convex viewport clips."""
from __future__ import annotations

from dataclasses import dataclass
import math

from ezdxf.math import Vec2


def box(points, radius=0.):
    return (min(p.x for p in points) - radius, min(p.y for p in points) - radius,
            max(p.x for p in points) + radius, max(p.y for p in points) + radius)


def contains(outer, inner, tol):
    return (outer[0] - tol <= inner[0] and outer[1] - tol <= inner[1]
            and outer[2] + tol >= inner[2] and outer[3] + tol >= inner[3])


def _distance(p, a, b):
    v = b - a
    if v.magnitude == 0:
        return p.distance(a)
    return p.distance(a + v * max(0., min(1., (p - a).dot(v) / v.dot(v))))


@dataclass(frozen=True)
class Span:
    """A single line or positive-weight Bézier piece. No implicit neighbours."""
    control: tuple[Vec2, ...]
    weights: tuple[float, ...] = ()

    def halves(self):
        # Rational de Casteljau at t=1/2. Every child stays in the convex
        # hull of its controls. Only the two endpoints are point witnesses.
        w = self.weights or (1.,) * len(self.control)
        row = list(zip(self.control, w))
        left, right = [row[0]], [row[-1]]
        while len(row) > 1:
            row = [(a + (b - a) * (v / (u + v)), (u + v) * .5)
                   for (a, u), (b, v) in zip(row, row[1:])]
            left.append(row[0])
            right.append(row[-1])
        for half in (left, right[::-1]):
            yield Span(tuple(p for p, _ in half), tuple(weight for _, weight in half))


@dataclass
class Shape:
    points: tuple[Vec2, ...]
    radius: float = 0.
    connected: bool = False
    # A conservative enclosure for curved linework, never a substitute for
    # an actual point when proving that a witness crosses the clip boundary.
    enclosure: tuple[Vec2, ...] = ()
    spans: tuple[Span, ...] = ()
    ring_point_counts: tuple[int, ...] = ()
    range_proof: str = ""

    def bounds(self):
        if self.spans and not self.enclosure:
            return box(tuple(p for s in self.spans for p in s.control))
        return box(self.enclosure or self.points, self.radius)

    def cost(self):
        return len(self.points) + sum(len(s.control) for s in self.spans)

    def transform(self, function, scale):
        return Shape(tuple(function(p) for p in self.points), self.radius * scale, self.connected,
                     tuple(function(p) for p in self.enclosure),
                     tuple(Span(tuple(function(p) for p in s.control), s.weights) for s in self.spans),
                     self.ring_point_counts, self.range_proof)


class Region:
    """A closed disk or a strictly convex polygon, expressed in one plane."""

    def __init__(self, points, radius=0.):
        pts = tuple(points)
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if not all(math.isfinite(c) for p in pts for c in p):
            raise ValueError("nonfinite_boundary")
        self.radius = radius
        self.planes = []
        if radius:
            if len(pts) != 1 or not math.isfinite(radius) or radius <= 0:
                raise ValueError("invalid_circle_boundary")
        else:
            if not 3 <= len(pts) <= 64:
                raise ValueError("unsupported_boundary_vertex_count")
            if (pts[1] - pts[0]).det(pts[2] - pts[1]) < 0:
                pts = tuple(reversed(pts))
            # Test every vertex against each oriented edge. A consistent turn
            # sign alone does not exclude self-crossing star polygons.
            for i, b in enumerate(pts):
                a = pts[i - 1]
                if a == b:
                    raise ValueError("zero_boundary_edge")
                normal = (b - a).orthogonal().normalize()
                if any((p - a).dot(normal) <= 0 for j, p in enumerate(pts)
                       if j not in (i, (i - 1) % len(pts))):
                    raise ValueError("unsupported_nonconvex_or_crossed_boundary")
                self.planes.append((a, normal))
        self.points = pts
        self.bounds = box(pts, radius)

    @classmethod
    def rectangle(cls, center, width, height):
        x, y = width / 2, height / 2
        return cls([center + Vec2(i, j) for i, j in ((-x, -y), (x, -y), (x, y), (-x, y))])

    def transform(self, function, scale):
        return Region([function(p) for p in self.points], self.radius * scale)

    def _clearance(self, p):
        if self.radius:
            return self.radius - p.distance(self.points[0])
        return min((p - a).dot(n) for a, n in self.planes)

    def _distance_to_area(self, p):
        if self._clearance(p) >= 0:
            return 0.
        return min(_distance(p, self.points[i - 1], b) for i, b in enumerate(self.points))

    def _intersects_segment(self, a, b, margin, *, strict=False):
        if self.radius:
            dist = _distance(self.points[0], a, b)
            return dist < self.radius - margin if strict else dist <= self.radius - margin
        # Intersect the segment's parameter interval with each half-plane.
        lo, hi = 0., 1.
        for corner, normal in self.planes:
            f = (a - corner).dot(normal) - margin
            g = (b - corner).dot(normal) - margin
            if f < 0 and g < 0:
                return False
            if f < 0:
                lo = max(lo, f / (f - g))
            elif g < 0:
                hi = min(hi, f / (f - g))
            if lo > hi:
                return False
        if strict:
            # A singleton or an interval on the offset line is tangency.
            return lo < hi and self._clearance(a + (b-a) * ((lo+hi)/2)) > margin
        return True

    def _separated(self, controls, tol):
        if self.radius:
            x, y, u, v = box(controls)
            p = self.points[0]
            return math.hypot(max(x-p.x, 0., p.x-u), max(y-p.y, 0., p.y-v)) > self.radius + tol
        return any(all((p-a).dot(n) < -tol for p in controls) for a, n in self.planes)

    def _classify_spans(self, shape, tol, spend):
        # A mixed hull proves nothing about a curved segment. Subdivide only
        # ambiguous pieces, never draw a chord across a curve or between rings.
        inside = outside = uncertain = False
        splits = 0
        for original in shape.spans:
            pending = [(original, 0)]
            while pending:
                span, depth = pending.pop()
                pts = span.control
                if depth and spend is not None:
                    spend(len(pts) * len(self.points))
                gaps = [self._clearance(p) for p in pts]
                inside |= max(gaps[0], gaps[-1]) > tol
                outside |= min(gaps[0], gaps[-1]) < -tol
                if inside and outside:
                    return "partial"
                if min(gaps) > tol or self._separated(pts, tol):
                    continue
                if len(pts) == 2:
                    a, b = pts
                    if not self._intersects_segment(a, b, -tol):
                        continue
                    if outside and self._intersects_segment(a, b, tol, strict=True):
                        return "partial"
                    uncertain = True
                elif (depth >= 16 or splits >= 256 or
                      max(p.distance(pts[0]) for p in pts) <= tol / 8):
                    uncertain = True
                else:
                    splits += 1
                    pending.extend((child, depth + 1) for child in span.halves())
        if uncertain:
            return "boundary"
        if inside:
            # Retain the existing full-envelope requirement for ARC and
            # bulged polylines under twisted paper transforms.
            if shape.enclosure and any(self._clearance(p) <= tol for p in shape.enclosure):
                return "boundary"
            return "inside"
        return "outside"

    def classify(self, shape, tol, spend=None):
        """inside / outside / partial / boundary. A circle is its rim, not a disk."""
        if shape.spans:
            return self._classify_spans(shape, tol, spend)
        pts, r = shape.points, shape.radius
        if r:
            p = pts[0]
            if self._clearance(p) - r > tol:
                return "inside"
            if self.radius:
                best = self.radius - abs(p.distance(self.points[0]) - r)
            else:
                # Distances to a connected convex area form a closed interval.
                best = min(r - self._distance_to_area(p), max(p.distance(v) for v in self.points) - r)
            if best < -tol:
                return "outside"
            if best > tol and self._clearance(p) - r < -tol:
                return "partial"
            return "boundary"
        gaps = [self._clearance(p) for p in pts]
        if shape.enclosure:
            if min(gaps) < -tol and max(gaps) > tol:
                return "partial"
            corners = shape.enclosure
            if min(self._clearance(c) for c in corners) > tol:
                return "inside"
            if self.radius:
                center = self.points[0]
                if Region(corners)._distance_to_area(center) > self.radius + tol:
                    return "outside"
            elif any(max((c - a).dot(n) for c in corners) < -tol for a, n in self.planes):
                return "outside"
            return "boundary"
        if min(gaps) > tol:
            return "inside"
        if min(gaps) < -tol and max(gaps) > tol:
            return "partial"
        if shape.connected and min(gaps) < -tol:
            if any(self._intersects_segment(a, b, tol) for a, b in zip(pts, pts[1:])):
                return "partial"
            if any(self._intersects_segment(a, b, -tol) for a, b in zip(pts, pts[1:])):
                return "boundary"
        return "outside" if max(gaps) < -tol else "boundary"

    def overlaps(self, other, tol):
        """Positive interior overlap, excluding tangency and a shared border."""
        if self.radius and other.radius:
            return self.points[0].distance(other.points[0]) < self.radius + other.radius - tol
        if self.radius:
            return other._distance_to_area(self.points[0]) < self.radius - tol
        if other.radius:
            return other.overlaps(self, tol)
        for region, opposite in ((self, other), (other, self)):
            if any(max((v - a).dot(n) for v in opposite.points) <= tol for a, n in region.planes):
                return False
        return True

    def same(self, other, tol):
        if bool(self.radius) != bool(other.radius) or len(self.points) != len(other.points):
            return False
        if abs(self.radius - other.radius) > tol:
            return False
        # Match cyclic vertices, without resampling or comparing only AABBs.
        start = min(range(len(other.points)), key=lambda i: self.points[0].distance(other.points[i]))
        return all(p.distance(other.points[(start + i) % len(other.points)]) <= tol
                   for i, p in enumerate(self.points))
