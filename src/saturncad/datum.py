"""Read-only inspection of saved linear/aligned dimensions and reviewed datums."""
from collections import Counter
from math import isfinite, ulp

from ezdxf.lldxf.const import DXFError
from ezdxf.math import Vec2

from . import dimensions, dxf
from .datum_constraints import (check_network, check_ordered_path, compare_paths, number,
                                ordered_edges, read_requirements)
from .datum_inference import Span, infer_unassigned
from .semantics_witness import FIELDS, SpatialIndex
from .units import INSUNITS, MM


class _Report:
    def __init__(self, tol, declared):
        self.tol = tol
        self.mode = "declared" if declared else "inferred"
        self.counts = Counter(dict(dimensions=0, linear_dimensions=0, inspected=0,
                                   requirements=0, matched=0, missing_required=0,
                                   optional_absent=0, unassigned=0, datum_candidates=0,
                                   groups=0, ordered_chains=0, findings_dropped=0))
        self.samples = {k: [] for k in ("error", "coverage", "review")}
        self.groups, self.checks = [], []
        self.codes, self.severities, self.excluded = Counter(), Counter(), Counter()

    def emit(self, code, severity, **data):
        self.codes[code] += 1
        self.severities[severity] += 1
        if len(self.samples[severity]) < 256:
            self.samples[severity].append(dict(code=code, severity=severity, **data))

    def group(self, group):
        self.counts["groups"] += 1
        if len(self.groups) < 64:
            self.groups.append(group)

    def finish(self, units, source):
        status = ("errors" if self.severities["error"] else
                  "incomplete" if self.severities["coverage"] else
                  "review" if self.severities["review"] else "no_findings")
        findings = [entry for samples in self.samples.values() for entry in samples][:256]
        self.counts["findings_dropped"] = sum(self.codes.values()) - len(findings)
        summary = dict(self.counts, status=status, mode=self.mode, findings=sum(self.codes.values()),
                       by_code=dict(self.codes), by_severity=dict(self.severities),
                       excluded_types=dict(self.excluded),
                       groups_omitted=self.counts["groups"] - len(self.groups),
                       checks_omitted=self.counts["matched"] - len(self.checks))
        return dict(schema="saturncad.datum.v1", scope="modelspace_xy_linear", status=status,
                    requires_review=True, approval_verified=False, source=source,
                    units=units, tolerance_mm=self.tol, summary=summary, findings=findings,
                    groups=self.groups, checks=self.checks)


def _display(entity, h, scale, report):
    # Reuse the existing independent rendered-label parser, including DIMLFAC,
    # decimal/fractional rounding and imperial format. Never add it to model tolerance.
    if entity.dxf.text not in ("", "<>"):
        report.emit("dimension_text_override", "review", handle=h)
    try:
        block = entity.get_geometry_block()
        if block is not None and len(block) > 1024:
            report.emit("display_scan_limited", "coverage", handle=h)
            return "unverified"
        evidence = dimensions.cache_evidence(entity, report.tol / scale)
    except (DXFError, ValueError, TypeError, IndexError, ArithmeticError):
        evidence = None
    if evidence is None:
        report.emit("display_unverified", "review", handle=h)
        return "unverified"
    if not evidence["matches"]:
        report.emit("display_mismatch", "error", handle=h, cached_display=evidence["cached_display"],
                    expected_display=evidence["display_expected"])
        return "mismatch"
    return "consistent"


def _read(entity, h, scale, report):
    kind, fields = FIELDS[entity.dimtype]
    if tuple(entity.dxf.extrusion) != (0., 0., 1.):
        raise ValueError("unsupported_extrusion")
    points = [entity.dxf.get(key) for key in fields]
    if any(p is None for p in points):
        raise ValueError("missing_witness")
    if any(not isfinite(x * scale) or ulp(x * scale) > report.tol for p in points for x in p):
        raise ValueError("coordinate_resolution")
    if any(abs(p.z * scale) > report.tol for p in points):
        raise ValueError("nonplanar_witness")
    a, b = (Vec2(p) * scale for p in points)
    value = entity.get_measurement() * scale
    if not isfinite(value) or value <= report.tol or ulp(value) > report.tol:
        raise ValueError("invalid_or_unresolved_length")
    axis = ((b - a).normalize() if entity.dimtype == 1 else
            Vec2.from_deg_angle(entity.dxf.get("angle", 0.) % 360))
    projected = abs((b - a).dot(axis))
    if not isfinite(projected) or abs(projected - value) > report.tol:
        raise ValueError("inconsistent_projection")
    return Span(h, kind, a, b, axis, value, _display(entity, h, scale, report))


def _scan(space, scale, wanted, report):
    spans, types = {}, {}
    for entity in space:
        h = entity.dxf.handle.upper()
        kind = entity.dxftype()
        if h in wanted:
            types[h] = kind
        if kind != "DIMENSION":
            continue
        report.counts["dimensions"] += 1
        if entity.dimtype not in (0, 1):
            key = FIELDS.get(entity.dimtype, (str(entity.dimtype),))[0]
            report.excluded[key] += 1
            types[h] = key
            continue
        report.counts["linear_dimensions"] += 1
        types[h] = kind
        try:
            spans[h] = _read(entity, h, scale, report)
        except (ValueError, DXFError, ArithmeticError, TypeError) as error:
            report.emit("unusable_dimension", "coverage", handle=h, reason=str(error)[:96])
    report.counts["inspected"] = len(spans)
    return spans, types


def _match(group, edge, span, joints, report):
    # DXF witness order may be reversed. Resolve against both approved XY
    # coordinates, not only the distance or the projected station coordinate.
    p, q = span.a, span.b
    a, b = group.points[edge.start], group.points[edge.end]
    if max(p.distance(b), q.distance(a)) < max(p.distance(a), q.distance(b)):
        p, q = q, p
    errors = [p.distance(a), q.distance(b)]
    info = dict(group=group.id, dimension=edge.id, handle=span.handle)
    if max(errors) > report.tol:
        report.emit("witness_drift", "error", **info, errors_mm=errors,
                    expected_mm=[list(a), list(b)], actual_mm=[list(p), list(q)])
    for station, point in ((edge.start, p), (edge.end, q)):
        joints.setdefault(station, []).append((point, span.handle))
    cross = abs(group.axis.det(span.axis)) * max(span.length, edge.value)
    if cross > report.tol:
        report.emit("direction_mismatch", "error", **info, transverse_mm=cross)
    if abs(span.length - edge.value) > report.tol:
        report.emit("physical_value_mismatch", "error", **info, expected_mm=edge.value,
                    measured_mm=span.length, delta_mm=span.length - edge.value)
    report.counts["matched"] += 1
    if len(report.checks) < 256:
        report.checks.append(dict(**info, kind=span.kind, role=edge.role, required=edge.required,
                                  expected_mm=edge.value, measured_mm=span.length,
                                  witness_errors_mm=errors, display=span.display))
    origin = group.points[edge.start]
    pos = group.positions[edge.start]
    return (p - origin).dot(group.axis) + pos, (q - origin).dot(group.axis) + pos, span.length


def _joint(group, station, samples, report):
    """Bound the dispersion even for a datum shared by thousands of spans."""
    if len(samples) < 2:
        return
    xs = [p.x for p, _ in samples]
    ys = [p.y for p, _ in samples]
    diagonal = Vec2(max(xs) - min(xs), max(ys) - min(ys)).magnitude
    if diagonal <= report.tol:
        return
    # A centre sample can be close to two mutually incompatible witnesses.
    # Seek a concrete separated pair. A box alone cannot prove a conflict.
    p, _ = samples[0]
    a, first = max(samples, key=lambda s: s[0].distance(p))
    b, last = max(samples, key=lambda s: s[0].distance(a))
    distance = a.distance(b)
    info = dict(group=group.id, station=station, handles=[first, last], distance_mm=distance)
    if distance > report.tol:
        report.emit("witness_disagreement", "error", **info)
    else:
        report.emit("witness_spread_unresolved", "review", **info, upper_mm=diagonal)


def _bind(group, edge, indexed, types, spans, used, report):
    h = edge.handle
    if h is None:
        if indexed is None:
            return None
        e = indexed.get(edge.id)
        if e is not None:
            h = e.dxf.handle.upper()
            types.setdefault(h, e.dxftype())
    info = dict(group=group.id, dimension=edge.id, handle=h, role=edge.role)
    if h not in types:
        if edge.required:
            report.counts["missing_required"] += 1
            report.emit("missing_required_dimension", "error", **info)
        else:
            report.counts["optional_absent"] += 1
        return None
    if h in used:
        report.emit("reused_dimension", "error", **info)
        return None
    used.add(h)
    if h not in spans:
        report.emit("incompatible_dimension", "error", **info, actual_type=types[h])
        return None
    return spans[h]


def _check_group(group, indexed, types, spans, used, known, report):
    measured, joints = {}, {}
    edges = ordered_edges(group)
    declared, declared_cycles = check_network(group, edges, None, report)
    for edge in edges:
        span = _bind(group, edge, indexed, types, spans, used, report)
        if span is not None:
            measured[edge.id] = _match(group, edge, span, joints, report)
    net, cycles = check_network(group, edges, measured, report)
    if all(e.role == "reference" or e.id in measured for e in edges):
        compare_paths(group, declared, net, report)
    ordered = check_ordered_path(group, measured, report)
    report.counts["ordered_chains"] += int(ordered)
    for k, samples in joints.items():
        _joint(group, k, samples, report)
        point = samples[0][0]
        root, _ = net.find(k)
        if net.size[root] > 1:
            known.add(point, 0, (point, group.axis, group.id, root))
    report.group(dict(mode="declared", id=group.id, angle_deg=group.angle, datum=group.datum,
                      count=len(edges), matched=len(measured), ordered_chain=ordered,
                      requirement_cycles=declared_cycles, measured_cycles=cycles))


def inspect_datums(doc, *, tolerance_mm, mm_per_unit=None, requirements=None) -> dict:
    """Check saved modelspace DIMENSIONs. No verification of approval or edit authority.

    See references/datum.md for the reviewed input contract. Unapproved or absent
    input activates inference only. No geometry is created or edited.
    """
    tol = number(tolerance_mm, "tolerance_mm", positive=True)
    groups = read_requirements(requirements, tol)
    report = _Report(tol, bool(groups))
    report.counts["requirements"] = sum(len(group.edges) for group in groups)
    source = requirements["source"] if groups else None
    code = int(doc.units)
    scale = ({code: MM[key] for key, code in INSUNITS.items()}.get(code) if mm_per_unit is None
             else number(mm_per_unit, "mm_per_unit", positive=True))
    units = dict(insunits=code, mm_per_unit=scale,
                 source="INSUNITS" if mm_per_unit is None else "override")
    if not groups:
        report.emit("requirements_absent" if requirements is None else "requirements_unapproved", "review")
    if scale is None:
        report.emit("unknown_units", "coverage", insunits=code)
        return report.finish(units, source)
    space = doc.modelspace()
    selectors = {edge.handle for group in groups for edge in group.edges}
    indexed = {}
    if None in selectors:
        try:
            indexed = dxf.indexed(space)
        except (ValueError, DXFError, TypeError):
            report.emit("ambiguous_saturncad_ids", "coverage")
            indexed = None
    spans, types = _scan(space, scale, selectors, report)
    if not spans:
        report.emit("no_usable_linear_dimensions", "review")
    used, known = set(), SpatialIndex(tol)
    for group in groups:
        _check_group(group, indexed, types, spans, used, known, report)
    infer_unassigned([s for h, s in spans.items() if h not in used], known, report)
    return report.finish(units, source)
