"""Conservative, bounded review of linear dimensions without approved roles."""
from collections import defaultdict
from dataclasses import dataclass
from math import degrees, pi

from ezdxf.math import Vec2

from .datum_constraints import Differences
from .semantics_witness import ProbeLimit, SpatialIndex


@dataclass
class Span:
    handle: str
    kind: str
    a: Vec2
    b: Vec2
    axis: Vec2
    length: float
    display: str


def _directions(spans, tol):
    # Choose the circular cut in the largest gap: 0 and 180 degrees describe
    # the same direction. Test cross-track drift at the actual span length.
    ordered = sorted(spans, key=lambda s: s.axis.angle % pi)
    cut = max(range(len(ordered)),
              key=lambda i: (ordered[i].axis.angle - ordered[i - 1].axis.angle) % pi)
    group = []
    for span in ordered[cut:] + ordered[:cut]:
        if group and abs(axis.det(span.axis)) * span.length > tol:
            yield axis, group
            group = []
        if not group:
            axis = span.axis
        group.append(span)
    yield axis, group


def _station(index, point):
    # Test fixed representatives to avoid joining a chain of almost-equal
    # coordinates. A point between two anchors has no unique assignment.
    candidates = [p for p in index.near(point) if p.distance(point) <= index.tol]
    if not candidates:
        index.add(point, 0, point)
        return point
    return candidates[0] if len(candidates) == 1 else None


def _common_endpoint(edges, axis):
    if len(edges) < 2:
        return None
    shared = set(edges[0][:2])
    nodes = set()
    for a, b, _ in edges:
        shared.intersection_update((a, b))
        nodes.update((a, b))
    if len(shared) != 1 or len(nodes) < 3:
        return None
    p = shared.pop()
    offsets = [(q - p).dot(axis) for q in nodes if q != p]
    return list(p) if min(offsets) > 0 or max(offsets) < 0 else None


def _components(axis, spans, report):
    index = SpatialIndex(report.tol)
    net = Differences()
    edges, seen = [], set()
    for span in sorted(spans, key=lambda s: (s.length, s.handle)):
        try:
            a, b = _station(index, span.a), _station(index, span.b)
        except ProbeLimit:
            report.emit("station_search_limited", "coverage", handle=span.handle)
            continue
        if a is None or b is None or a == b:
            report.emit("ambiguous_station", "review", handle=span.handle)
            continue
        if (b - a).dot(axis) < 0:
            a, b = b, a
        residual = span.length - (b - a).dot(axis)
        implied = net.difference(a, b, residual)
        if implied is not None:
            code = "duplicate_span_candidate" if (a, b) in seen else "reference_total_candidate"
            if abs(residual - implied) > report.tol:
                code = "inferred_chain_discrepancy"
            report.emit(code, "review", handle=span.handle, delta_mm=residual - implied)
        seen.add((a, b))
        edges.append((a, b, span.handle))
    components = defaultdict(list)
    for a, b, h in edges:
        components[net.find(a)[0]].append((a, b, h))
    for part in components.values():
        candidate = _common_endpoint(part, axis)
        if candidate is not None:
            report.counts["datum_candidates"] += 1
        report.group(dict(mode="inferred", angle_deg=degrees(axis.angle) % 180,
                          datum_candidate_mm=candidate, count=len(part),
                          sample_handles=[h for _, _, h in part[:8]]))


def _related(span, known):
    def matches(point):
        return {(group, root) for p, axis, group, root in known.near(point)
                if point.distance(p) <= known.tol and abs(axis.det(span.axis)) * span.length <= known.tol}

    return matches(span.a) & matches(span.b)


def infer_unassigned(spans, known, report):
    if not spans:
        return
    report.counts["unassigned"] = len(spans)
    report.emit("datum_and_necessity_unknown", "review", count=len(spans),
                sample_handles=[s.handle for s in spans[:8]])
    if known.levels:
        for span in spans:
            try:
                groups = _related(span, known)
            except ProbeLimit:
                report.emit("station_search_limited", "coverage", handle=span.handle)
                continue
            if groups:
                report.emit("unassigned_reference_candidate", "review",
                            handle=span.handle, groups=sorted({g for g, _ in groups})[:8])
    for axis, group in _directions(spans, report.tol):
        _components(axis, group, report)
