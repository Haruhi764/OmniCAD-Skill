"""Geometric evidence for DXF dimension witnesses, independent of display text."""
from math import floor, frexp, ldexp, tau

from ezdxf.math import Vec2


# A definition point is not necessarily a witness. In particular, do not use
# linear dimension line locations, angular arc locations or ordinate leaders.
FIELDS = {
    0: ("linear", ("defpoint2", "defpoint3")),
    1: ("aligned", ("defpoint2", "defpoint3")),
    2: ("angular_2l", ("defpoint2", "defpoint3", "defpoint4", "defpoint")),
    3: ("diameter", ("defpoint", "defpoint4")),
    4: ("radius", ("defpoint", "defpoint4")),
    5: ("angular_3p", ("defpoint2", "defpoint3", "defpoint4")),
    6: ("ordinate", ("defpoint", "defpoint2")),
}
_PROBE_LIMIT = 256
_MATCH_LIMIT = 12


class SpatialIndex:
    """One cell per object, one level per occupied binary scale.

    The centre is sufficient: the cell width exceeds both the bounding
    radius and tolerance combined. Always recheck true Euclidean distance.
    """

    def __init__(self, tolerance):
        self.tol = tolerance
        self.levels = {}

    def add(self, center, radius, item):
        size = ldexp(1.0, frexp(max(radius, self.tol))[1] + 1)
        cells = self.levels.setdefault(size, {})
        key = floor(center.x / size), floor(center.y / size)
        cells.setdefault(key, []).append(item)

    def near(self, point):
        probes = 0
        for size, cells in self.levels.items():
            x, y = floor(point.x / size), floor(point.y / size)
            for i in (x, x - 1, x + 1):
                for j in (y, y - 1, y + 1):
                    for item in cells.get((i, j), ()):
                        if probes >= _PROBE_LIMIT:
                            raise ProbeLimit
                        probes += 1
                        yield item


class ProbeLimit(Exception):
    """No uniqueness conclusion is valid after a partial lookup."""


def _rim_error(curve, point):
    delta = point - curve.center
    if curve.arc is not None:
        start, sweep = curve.arc
        if (delta.angle - start) % tau > sweep:
            # The closest point on a bounded arc can be an endpoint.
            return min(point.distance(curve.center + Vec2.from_angle(a, curve.radius))
                       for a in (start, start + sweep))
    return abs(delta.magnitude - curve.radius)


def _edge_error(a, b, point):
    direction = b - a
    if direction.magnitude == 0:
        return point.distance(a)
    ratio = max(0., min(1., (point - a).dot(direction) / direction.dot(direction)))
    return point.distance(a + direction * ratio)


class _WitnessIndex:
    def __init__(self, scene):
        self.tol = scene.tol
        self.anchors = SpatialIndex(self.tol)
        self.edges = SpatialIndex(self.tol)
        self.centers = SpatialIndex(self.tol)
        for curve in scene.curves:
            self.centers.add(curve.center, 0, curve)
            self.anchors.add(curve.center, 0, (curve.handle, "center", curve.center))
            self.edges.add(curve.center, curve.radius, curve)
        # A bulge's implicit centre is not itself a vertex. Only a radius
        # or diameter with a supporting rim can address that centre.
        for curve in scene.embedded_arcs:
            self.centers.add(curve.center, 0, curve)
            self.edges.add(curve.center, curve.radius, curve)
        for h, a, b in scene.embedded_lines:
            self.edges.add((a + b) * .5, a.distance(b) / 2, (h, a, b))
        for h, points, closed, straight in scene.paths:
            for p in points:
                self.anchors.add(p, 0, (h, "vertex", p))
            if straight:
                for i in range(len(points) if closed else len(points) - 1):
                    a, b = points[i], points[(i + 1) % len(points)]
                    self.edges.add((a + b) * .5, a.distance(b) / 2, (h, a, b))

    def generic(self, point):
        for h, role, anchor in self.anchors.near(point):
            yield h, role, point.distance(anchor)
        for edge in self.edges.near(point):
            if isinstance(edge, tuple):
                h, a, b = edge
                yield h, "segment", _edge_error(a, b, point)
            else:
                yield edge.handle, "rim", _rim_error(edge, point)

    def circular(self, kind, points, index):
        # Require the same compatible curve for both defining points.
        a, b = points
        center = a if kind == "radius" else (a + b) * .5
        radius = center.distance(b)
        if radius <= self.tol:
            return
        for c in self.centers.near(center):
            if c.center.distance(center) > self.tol or abs(c.radius - radius) > self.tol:
                continue
            errors = (a.distance(c.center) if kind == "radius" else _rim_error(c, a),
                      _rim_error(c, b))
            if max(errors) <= self.tol:
                role = "center" if index == 0 and kind == "radius" else "rim"
                yield c.handle, role, errors[index]

    def lookup(self, dim, i):
        point = dim.points[i]
        source = (self.circular(dim.kind, dim.points, i)
                  if dim.kind in ("radius", "diameter") else self.generic(point))
        matches = {}
        limited = False
        try:
            for handle, role, distance in source:
                if distance > self.tol:
                    continue
                if handle not in matches and len(matches) == _MATCH_LIMIT:
                    limited = True
                    break
                if handle not in matches or distance < matches[handle]["error_mm"]:
                    matches[handle] = dict(handle=handle, role=role, error_mm=distance)
        except ProbeLimit:
            limited = True
        status = ("limited" if limited else "ambiguous" if len(matches) > 1
                  else "unique" if matches else "unmatched")
        return dict(field=dim.fields[i], point_mm=list(point), status=status,
                    matches=[matches[h] for h in sorted(matches)])


def dependencies(scene):
    if not scene.dimensions:
        return []
    index = _WitnessIndex(scene)
    results = []
    for dim in scene.dimensions:
        witnesses = [index.lookup(dim, i) for i in range(len(dim.points))]
        handles = sorted({m["handle"] for w in witnesses for m in w["matches"]})
        unique = all(w["status"] == "unique" for w in witnesses)
        interior = any(m["role"] == "segment" for w in witnesses for m in w["matches"])
        confidence = "none" if not handles else "low"
        if unique and not interior:
            confidence = "high" if dim.kind in ("radius", "diameter") else "medium"
        results.append(dict(dimension=dim.handle, kind=dim.kind, handles=handles,
                            confidence=confidence, witnesses=witnesses, association_verified=False))
    return results
