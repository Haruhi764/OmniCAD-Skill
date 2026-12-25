"""Finite, independently validated model paths for saved viewport checks."""
from __future__ import annotations

from itertools import groupby
import math

from ezdxf.entities.boundary_paths import ArcEdge, LineEdge, PolylinePath
from ezdxf.math import BSpline, Vec2

from .detail_views_geometry import Shape, Span
from .regions import _near
from .spatial import candidate_pairs
from .topology_entities import Budget, Limit, paths
from .topology_geometry import contacts, unit


def _point(p, scale, tol):
    if (not all(math.isfinite(x) and abs(x) <= 1e100 for x in p)
            or (len(p) > 2 and abs(p[2] * scale) > tol)):
        raise ValueError("unresolved_model_coordinate")
    v = Vec2(p) * scale
    if max(math.ulp(v.x), math.ulp(v.y)) * 16 > tol:
        raise ValueError("unresolved_model_coordinate")
    return v


def _vec(z):
    return Vec2(z.real, z.imag)


def conic(center, major, minor, start, sweep):
    """Exact rational quadratics over at most a quadrant per span."""
    count = math.ceil(abs(sweep) / (math.pi / 2))
    if not 1 <= count <= 4:
        raise ValueError("unresolved_curve_sweep")
    delta = sweep / count
    w = math.cos(delta / 2)

    def radial(angle):
        u = unit(angle)
        return major * u.real + minor * u.imag

    a = center + radial(start)
    for i in range(count):
        b = center + radial(start + (i + 1) * delta)
        control = center + radial(start + (i + .5) * delta) / w
        yield Span((a, control, b), (1., w, 1.))
        a = b


def edge_spans(edge, scale, tol):
    """Map one native line or signed circular edge to model millimetres."""
    if edge.length <= edge.epsilon or edge.epsilon * scale > tol / 4:
        raise ValueError("unresolved_boundary_edge")
    if edge.center is None:
        yield Span((_point(_vec(edge.a), scale, tol), _point(_vec(edge.b), scale, tol)))
        return
    if not 0 < edge.radius <= 1e100:
        raise ValueError("unresolved_curve_extent")
    center = _point(_vec(edge.center), scale, tol)
    ray = _vec(edge.a - edge.center).normalize(edge.radius * scale)
    yield from conic(center, ray, ray.orthogonal(), 0., edge.turn)


def _shape(spans, proof, tol, rings=()):
    for s in spans:
        for p in s.control:
            _point(p, 1., tol)
    if not spans:
        raise ValueError("empty_boundary")
    # Return on-curve endpoints only. Control handles bound the range but
    # must never be reported as visible points or connected as polylines.
    samples = []
    lengths = []
    start = 0
    for count in rings or (len(spans),):
        samples.append(spans[start].control[0])
        samples.extend(s.control[-1] for s in spans[start:start+count])
        lengths.append(count+1)
        start += count
    return Shape(tuple(samples), spans=tuple(spans),
                 ring_point_counts=tuple(lengths) if rings else (), range_proof=proof)


def _simple_loops(loops, tol, spend):
    """Simple, disjoint paths in any order. No single-outer-loop assumption."""
    sides, owners, boxes = [], [], []
    for loop, edges in enumerate(loops):
        for i, e in enumerate(edges):
            prev = edges[i-1]
            if abs(prev.b-e.a) > max(e.epsilon, prev.epsilon):
                raise ValueError("open_hatch_boundary")
            if e.length <= e.epsilon or e.epsilon > tol / 4:
                raise ValueError("unresolved_boundary_edge")
            if len(edges) == 1 and abs(e.turn) != math.tau:
                raise ValueError("open_hatch_boundary")
            sides.append(e)
            owners.append((loop, i))
            boxes.append(e.box())
    for a, b in candidate_pairs(boxes, tol):
        spend()
        e, f = sides[a], sides[b]
        group, i = owners[a]
        other, j = owners[b]
        count = len(loops[group])
        overlap, points = contacts(e, f)
        # Two complementary semicircles share both joins. Every other
        # contact is invalid, including positive-length adjacent retraces.
        shared = []
        if group == other:
            if (i+1) % count == j:
                shared.append(e.b)
            if (j+1) % count == i:
                shared.append(f.b)
        if shared:
            if overlap or any(min(abs(p-s) for s in shared) > max(e.epsilon, f.epsilon)
                              for p in points):
                raise ValueError("self_intersecting_hatch")
        elif overlap or points or _near(e, f, tol):
            raise ValueError("self_intersecting_hatch" if group == other
                             else "intersecting_or_close_hatch_loops")


def hatch_boundary(entity, scale, tol, spend):
    """Only saved, active boundaries are witnesses, never an inferred fill."""
    if (not 1 <= len(entity.paths) <= 64 or entity.dxf.hatch_style not in (0, 1, 2)
            or not abs(entity.dxf.elevation.z * scale) <= tol):
        raise ValueError("unsupported_hatch")
    total = 0
    for path in entity.paths:
        poly = isinstance(path, PolylinePath)
        size = len(path.vertices) if poly else len(path.edges)
        total += size
        if total > 512:
            raise ValueError("hatch_edge_limit")
        if not size or (poly and (not path.is_closed or size < 2)):
            raise ValueError("open_hatch_boundary")
        if not poly and any(not isinstance(e, (LineEdge, ArcEdge)) for e in path.edges):
            raise ValueError("unsupported_hatch_boundary")
    spend(total)
    active = {id(p) for p in entity.paths.rendering_paths(entity.dxf.hatch_style)}
    if not active:
        raise ValueError("missing_active_hatch_path")
    try:
        traces = list(paths(entity, Budget(512), tol / scale))
    except Limit as exc:
        raise ValueError("hatch_edge_limit") from exc
    _simple_loops([trace.edges for trace in traces], tol / scale, spend)
    spans, sizes = [], []
    for trace in traces:
        if id(entity.paths[trace.loop]) not in active:
            continue
        start = len(spans)
        for edge in trace.edges:
            spans.extend(edge_spans(edge, scale, tol))
        sizes.append(len(spans)-start)
    return _shape(spans, "independent_hatch_boundaries", tol, sizes)


def ellipse_shape(entity, scale, tol, spend):
    d = entity.dxf
    axis = d.major_axis
    # Restrict the supported DXF family to principal WCS axes. View twist
    # is independent and is applied to the resulting controls.
    if (axis.z or bool(axis.x) == bool(axis.y) or not 0 < d.ratio <= 1
            or not all(math.isfinite(k) and abs(k) <= math.tau
                       for k in (d.start_param, d.end_param))):
        raise ValueError("unsupported_ELLIPSE")
    delta = d.end_param - d.start_param
    if not 0 < abs(delta) <= math.tau:
        raise ValueError("unresolved_curve_sweep")
    center = _point(d.center, scale, tol)
    major = _point(axis, scale, tol)
    minor = major.orthogonal() * d.ratio
    if minor.magnitude <= 16 * max(math.ulp(k) for k in (*center, *major)):
        raise ValueError("unresolved_curve_extent")
    spend(4)
    sweep = delta % math.tau or math.tau
    return _shape(list(conic(center, major, minor, d.start_param, sweep)),
                  "rational_ellipse", tol)


def _knots(values, n, degree):
    if len(values) != n + degree + 1 or not all(math.isfinite(k) for k in values):
        raise ValueError("invalid_spline_knots")
    span = values[-1] - values[0]
    if not math.isfinite(span) or span <= 0:
        raise ValueError("invalid_spline_knots")
    knots = tuple((k-values[0])/span for k in values)
    if any(a > b or (a != b and math.isclose(x, y, abs_tol=16*math.ulp(1.)))
           for a, b, x, y in zip(values, values[1:], knots, knots[1:])):
        raise ValueError("unresolved_spline_knots")
    groups = [(k, len(list(group))) for k, group in groupby(knots)]
    if (groups[0][1] != degree+1 or groups[-1][1] != degree+1
            or any(m > degree for _, m in groups[1:-1])):
        raise ValueError("unsupported_spline_knots")
    return knots


def spline_shape(entity, scale, tol, spend):
    """Bound clamped non-rational B-splines by their Bézier control hulls."""
    d = entity.dxf
    degree = d.degree
    n, m = len(entity.control_points), len(entity.fit_points)
    if (d.flags & ~8 or len(entity.weights) or degree not in (1, 2, 3)
            or n > 256 or m > 64 or bool(n) == bool(m)):
        raise ValueError("unsupported_SPLINE")
    if m:
        if (degree != 3 or m < 3 or len(entity.knots)
                or d.hasattr("start_tangent") or d.hasattr("end_tangent")):
            raise ValueError("unsupported_fit_spline")
        spend(m**3)
        fit = [_point(p, scale, tol) for p in entity.fit_points]
        if any(a == b for a, b in zip(fit, fit[1:])):
            raise ValueError("repeated_spline_fit_point")
        curve = entity.construction_tool()
        knots = _knots(curve.knots(), curve.count, degree)
        params = sorted(set(knots))
        if (len(params) != m or any(_point(curve.point(u), scale, tol).distance(p) > tol/8
                                    for u, p in zip(params, fit))):
            raise ValueError("unverified_spline_fit")
        proof = "ezdxf_cubic_fit_hulls"
    else:
        if n <= degree:
            raise ValueError("invalid_spline_controls")
        spend(n * (degree+1))
        knots = _knots(entity.knots, n, degree)
        curve = BSpline(entity.control_points, order=degree+1, knots=knots)
        proof = "clamped_spline_hulls"
    control = [_point(p, scale, tol) for p in curve.control_points]
    if all(p == control[0] for p in control):
        raise ValueError("collapsed_spline")
    spans = [Span(tuple(_point(p, scale, tol) for p in piece))
             for piece in curve.bezier_decomposition()]
    if len(spans) != len(set(knots))-1:
        raise ValueError("unresolved_spline_spans")
    return _shape(spans, proof, tol)
