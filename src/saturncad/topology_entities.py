"""Read model-space curves without modifying the DXF or exploding inserts."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import groupby
from math import atan, ceil, isclose, isfinite, radians, sqrt, tau, ulp

from ezdxf.entities.boundary_paths import ArcEdge, EllipseEdge, LineEdge, PolylinePath, SplineEdge
from ezdxf.math import BSpline

from .topology_geometry import Edge, coordinate_key, unit


SUPPORTED = frozenset(('LINE', 'ARC', 'CIRCLE', 'LWPOLYLINE', 'POLYLINE',
                       'HATCH', 'ELLIPSE', 'SPLINE'))


class Invalid(ValueError):
    """An invalid entity or primitive in the input."""


class Unsupported(ValueError):
    """A known coverage or numerical limitation, not a geometry violation."""


class Limit(Exception):
    """Stop without making negative claims from an incomplete scan."""


class Budget:
    def __init__(self, limit):
        self.limit = limit
        self.used = 0

    def take(self, n=1):
        if self.used + n > self.limit:
            raise Limit('max_segments')
        self.used += n


@dataclass(slots=True)
class Path:
    z: float
    edges: list[Edge]
    closed: bool | None = None   # DXF flag, if the entity has one
    loop: int | None = None     # HATCH paths have their own namespace
    key: tuple | None = None
    approximation: float = 0.0
    computed_ends: bool = False
    simple: bool = False


def number(value):
    v = float(value)
    if not isfinite(v):
        raise Invalid('non_finite')
    if abs(v) > 1e135:
        raise Unsupported('numeric_range')
    return v


def xy(point, sign=1):
    return complex(sign * number(point[0]), number(point[1]))


def normal(extrusion):
    x, y, z = map(number, extrusion)
    if x or y:
        raise Unsupported('non_planar')
    if not z:
        raise Invalid('invalid_normal')
    return 1 if z > 0 else -1


def reflect(p, sign):
    return p if sign > 0 else -p.conjugate()


def span(start, end, period):
    a, b = number(start), number(end)
    if a == b:
        raise Invalid('zero_sweep')
    if max(ulp(a), ulp(b)) > period * 1e-9:
        raise Unsupported('angular_resolution')
    return (b - a) % period or period


def arc(center, radius, start, end, sign, ccw=True):
    r = number(radius)
    if r <= 0:
        raise Invalid('invalid_radius')
    sweep = radians(span(start, end, 360.0))
    c = xy(center, sign)
    a = c + r * reflect(unit(radians(start % 360.0)), sign)
    b = c + r * reflect(unit(radians(end % 360.0)), sign)
    if sweep == tau:
        b = a
    if not ccw:
        a, b, sweep = b, a, -sweep
    return Edge(a, b, c, r, sign * sweep)


def bulged(a, b, bulge):
    if not bulge or a == b:
        return Edge(a, b)
    # OCS handedness was already applied to both points and the signed bulge.
    turn = 4 * atan(bulge)
    if abs(turn) == tau or abs(bulge) < 1e-135:
        raise Unsupported('angular_resolution')
    offset = (1 / bulge - bulge) / 4
    center = (a + b) / 2 + 1j * (b - a) * offset
    radius = number(abs(b - a) * (abs(bulge) + 1 / abs(bulge)) / 4)
    if not radius:
        raise Unsupported('numeric_range')
    return Edge(a, b, center, radius, turn)


def polyline(vertices, count, closed, sign, budget):
    budget.take(max(1, count if closed else count - 1))
    if count < 2:
        raise Invalid('too_few_vertices')
    points = [(xy(p, sign), sign * number(b)) for p, b in vertices]
    return [bulged(a, points[(k + 1) % count][0], b)
            for k, (a, b) in enumerate(points) if closed or k + 1 < count]


def legacy_vertices(entity, z):
    # Follow POLYLINE.points_in_wcs(): a nonzero header elevation takes
    # precedence. Otherwise the VERTEX coordinates can carry the actual Z.
    use_vertices = not entity.dxf.elevation.z
    for vertex in entity.vertices:
        location = vertex.dxf.location
        if use_vertices and number(location.z) != z:
            raise Unsupported('non_planar')
        yield location, vertex.dxf.bulge


def ellipse(center, major, ratio, start, end, sign, budget, error, ccw=True, full=False):
    """The second derivative norm is at most the major radius."""
    ratio = number(ratio)
    r = abs(major)
    if not r or not 0 < ratio <= 1:
        raise Invalid('invalid_ellipse')
    sweep = tau if full else span(start, end, tau)
    minor = sign * 1j * major * ratio

    def point(angle):
        p = unit(angle)
        return center + p.real * major + p.imag * minor

    # At least four chords for a full ring even if it is below tolerance.
    n = max(4, ceil(sweep * sqrt(r / (8 * error))))
    budget.take(n)
    a = start % tau
    points = [point(a + sweep * k / n) for k in range(n)]
    points.append(points[0] if sweep == tau else point(end % tau))
    if not ccw:
        points.reverse()
    key = ('ellipse', coordinate_key(center), coordinate_key(major),
           ratio, sign, a if sweep < tau else 0., sweep)
    return [Edge(p, q) for p, q in zip(points, points[1:])], key


def bezier_edges(control, origin, error, budget):
    """De Casteljau subdivision with a convex-hull chord deviation bound."""
    stack = [(control, 0)]
    degree = len(control) - 1
    while stack:
        points, level = stack.pop()
        a, b = points[0], points[-1]
        deviation = max(abs(p - (a + (b - a) * (i / degree))) for i, p in enumerate(points))
        if deviation <= error and (a != b or not deviation):
            budget.take()
            yield Edge(origin + a, origin + b)
            continue
        if level == 48:
            raise Unsupported('curve_resolution')
        left, right = [a], [b]
        while len(points) > 1:
            points = [(x + y) * .5 for x, y in zip(points, points[1:])]
            left.append(points[0])
            right.append(points[-1])
        stack.append((right[::-1], level + 1))
        stack.append((left, level + 1))


def spline(control, knots, weights, degree, sign, budget, error, wcs=False):
    """Only clamped, non-rational B-splines with explicit control points."""
    n = len(control)
    if not n or len(weights) or not 1 <= degree <= 8:
        raise Unsupported('unsupported_spline')
    if n <= degree or len(knots) != n + degree + 1:
        raise Invalid('invalid_spline')
    budget.take(n)
    if wcs:
        z = number(control[0][2])
        if any(number(p[2]) != z for p in control):
            raise Unsupported('non_planar')
    points = tuple(xy(p, sign) for p in control)
    if all(p == points[0] for p in points):
        raise Invalid('collapsed_spline')
    values = tuple(number(k) for k in knots)
    if any(x > y for x, y in zip(values, values[1:])) or values[0] == values[-1]:
        raise Invalid('invalid_spline')
    # Match BSpline normalization before guarding against merged knot spans.
    normalized = tuple((v - values[0]) / (values[-1] - values[0]) for v in values)
    if any(a != b and isclose(x, y)
           for a, b, x, y in zip(values, values[1:], normalized, normalized[1:])):
        raise Unsupported('unsupported_knots')
    groups = [(k, len(list(it))) for k, it in groupby(normalized)]
    if (groups[0][1] != degree + 1 or groups[-1][1] != degree + 1
            or any(m > degree for _, m in groups[1:-1])):
        raise Unsupported('unsupported_knots')
    origin = points[0]
    local = [(p.real - origin.real, p.imag - origin.imag) for p in points]
    curve = BSpline(local, order=degree + 1, knots=normalized)
    edges = []
    for piece in curve.bezier_decomposition():
        edges.extend(bezier_edges([xy(p) for p in piece], origin, error, budget))
    return edges, ('spline', degree, tuple(map(coordinate_key, points)), values)


def hatch_edges(path, sign, budget, error):
    edges = []
    approximate = False
    for e in path.edges:
        if isinstance(e, LineEdge):
            budget.take()
            edges.append(Edge(xy(e.start, sign), xy(e.end, sign)))
        elif isinstance(e, ArcEdge):
            budget.take()
            edges.append(arc(e.center, e.radius, e.start_angle, e.end_angle, sign, e.ccw))
        elif isinstance(e, EllipseEdge):
            # DXF stores geometric angles here, not ellipse parameters.
            # Angle-to-parameter conversion alone can lose the 360° seam.
            full = span(e.start_angle, e.end_angle, 360.) == 360.
            part, _ = ellipse(xy(e.center, sign), xy(e.major_axis, sign), e.ratio,
                              e.start_param, e.end_param, sign, budget, error, e.ccw, full)
            edges.extend(part)
            approximate = True
        elif isinstance(e, SplineEdge):
            if e.rational or e.periodic:
                raise Unsupported('unsupported_spline')
            part, _ = spline(e.control_points, e.knot_values, e.weights, e.degree,
                             sign, budget, error)
            edges.extend(part)
            approximate = True
        else:
            raise Unsupported('unsupported_hatch_edge')
    if not edges:
        raise Invalid('empty_boundary')
    return edges, error if approximate else 0.


def paths(entity, budget, tolerance):
    """Yield independent traces at a single, exact WCS Z coordinate."""
    kind = entity.dxftype()
    d = entity.dxf
    error = tolerance / 8
    if number(getattr(d, 'thickness', 0)):
        raise Unsupported('thickness')
    if kind == 'LINE':
        budget.take()
        z = number(d.start.z)
        if z != number(d.end.z):
            raise Unsupported('non_planar')
        yield Path(z, [Edge(xy(d.start), xy(d.end))])
    elif kind in ('CIRCLE', 'ARC'):
        budget.take()
        sign = normal(d.extrusion)
        angles = (d.start_angle, d.end_angle) if kind == 'ARC' else (0., 360.)
        edge = arc(d.center, d.radius, *angles, sign)
        yield Path(sign * number(d.center.z), [edge], computed_ends=True)
    elif kind in ('LWPOLYLINE', 'POLYLINE'):
        if kind == 'LWPOLYLINE':
            vertices = ((p, p[4]) for p in entity)
            closed, z = entity.closed, number(d.elevation)
        else:
            if not entity.is_2d_polyline or d.flags & 6:
                raise Unsupported('unsupported_polyline')
            closed, z = entity.is_closed, number(d.elevation.z)
            if not z and len(entity):
                z = number(entity.vertices[0].dxf.location.z)
            vertices = legacy_vertices(entity, z)
        sign = normal(d.extrusion)
        edges = polyline(vertices, len(entity), closed, sign, budget)
        yield Path(sign * z, edges, bool(closed))
    elif kind == 'HATCH':
        sign = normal(d.extrusion)
        z = sign * number(d.elevation.z)
        if not len(entity.paths):
            raise Invalid('empty_boundary')
        for i, path in enumerate(entity.paths):
            if isinstance(path, PolylinePath):
                vertices = ((p, p[2]) for p in path.vertices)
                edges = polyline(vertices, len(path.vertices), path.is_closed, sign, budget)
                yield Path(z, edges, bool(path.is_closed), i)
            else:
                edges, deviation = hatch_edges(path, sign, budget, error)
                yield Path(z, edges, loop=i, approximation=deviation, computed_ends=True)
    elif kind == 'ELLIPSE':
        sign = normal(d.extrusion)
        if number(d.major_axis.z):
            raise Unsupported('non_planar')
        edges, key = ellipse(xy(d.center), xy(d.major_axis), d.ratio, d.start_param,
                             d.end_param, sign, budget, error)
        yield Path(number(d.center.z), edges, key=key, approximation=error,
                   computed_ends=True, simple=True)
    elif kind == 'SPLINE':
        if d.flags & 6:  # periodic or rational
            raise Unsupported('unsupported_spline')
        edges, key = spline(entity.control_points, entity.knots, entity.weights, d.degree,
                            1, budget, error, wcs=True)
        z = number(entity.control_points[0][2])
        yield Path(z, edges, bool(entity.closed), key=key, approximation=error)
