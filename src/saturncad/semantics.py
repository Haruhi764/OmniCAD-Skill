"""Read-only engineering hypotheses on an ezdxf modelspace, in millimetres."""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from numbers import Real

from ezdxf.math import Vec2

from .semantics_partition import rectangular_banks
from .semantics_patterns import circle_patterns, line_patterns, mirror_patterns
from .semantics_witness import FIELDS, dependencies
from .units import INSUNITS, MM

FEATURE_TYPES=frozenset({"LINE","LWPOLYLINE","CIRCLE","ARC","DIMENSION"})


@dataclass
class _Curve:
    handle: str
    center: Vec2
    radius: float
    layer: str
    role: str
    arc: tuple[float, float] | None


@dataclass
class _Dimension:
    handle: str
    kind: str
    fields: tuple
    points: list[Vec2]


class _Skip(Exception):
    pass


def _role(layer, linetype):
    # Hints only. Never parse text labels, attribute content or block names.
    words = set(re.findall(r"[A-Z]+", layer))
    if (words & {"DIM", "DIMS", "DIMENSION", "DIMENSIONS", "ANNO", "ANNOTATION",
                 "MARKER", "MARKERS", "CALLOUT", "NOTES", "SYMBOL", "SYMBOLS", "TEXT",
                 "LABEL", "LABELS", "BUBBLE", "BUBBLES", "HATCH", "DEFPOINTS", "BORDER"}
            or any(s in layer for s in ("符号", "标注", "文字", "图框", "气泡"))):
        return "annotation"
    if (words & {"AXIS", "AXES", "GRID", "CENTER", "CENTRE", "CENTERLINE", "PCD", "PITCH"}
            or any(s in layer for s in ("轴线", "轴网", "中心线", "分度圆"))
            or linetype.startswith(("CENTER", "CENTRE", "AXIS"))):
        return "axis"
    if words & {"WALL", "WALLS"} or "墙" in layer:
        return "wall"
    if words & {"HOLE", "HOLES", "DRILL", "DRILLING", "BORE"} or "孔" in layer:
        return "hole"
    return "neutral"


class _Scene:
    def __init__(self, doc, scale, tol, curved_witnesses):
        self.tol = tol
        self.scale = scale
        self.curves = []
        self.curved_witnesses = curved_witnesses
        self.embedded_arcs = []
        self.embedded_lines = []
        self.lines = defaultdict(list)
        self.paths = []
        self.dimensions = []
        self.ignored = Counter()
        self.excluded_geometry = 0
        self.limits = Counter()
        self.count = 0
        linetypes = {layer.dxf.name.upper(): layer.dxf.linetype.upper() for layer in doc.layers}
        for entity in doc.modelspace():
            self.count += 1
            try:
                self._read(entity, linetypes)
            except _Skip as issue:
                self.ignored[str(issue)] += 1
                if entity.dxftype() in FEATURE_TYPES:
                    self.excluded_geometry += 1

    def _length(self, value):
        mm = value * self.scale
        if not math.isfinite(mm) or math.ulp(mm) > self.tol:
            raise _Skip("nonfinite_or_insufficient_precision")
        return mm

    def _point(self, p):
        if p is None:
            raise _Skip("missing_definition_point")
        if abs(self._length(p[2])) > self.tol:
            raise _Skip("outside_xy_plane")
        return Vec2(self._length(p[0]), self._length(p[1]))

    def _read(self, entity, linetypes):
        kind, dxf = entity.dxftype(), entity.dxf
        if kind not in FEATURE_TYPES:
            raise _Skip(kind)
        h = dxf.handle
        if not h:
            raise _Skip("missing_handle")
        h = h.upper()
        if tuple(dxf.extrusion) != (0., 0., 1.):
            raise _Skip("unsupported_extrusion")
        if kind == "DIMENSION":
            if entity.dimtype not in FIELDS:
                raise _Skip("unsupported_dimension")
            name, fields = FIELDS[entity.dimtype]
            points = [self._point(dxf.get(f)) for f in fields]
            if points[0].distance(points[1]) <= self.tol and entity.dimtype in (0, 1, 3, 4):
                raise _Skip("degenerate_dimension")
            self.dimensions.append(_Dimension(h, name, fields, points))
            return
        if abs(self._length(dxf.thickness)) > self.tol:
            raise _Skip("nonzero_thickness")
        layer = dxf.layer.upper()
        lt = dxf.linetype.upper()
        role = _role(layer, linetypes.get(layer, "") if lt == "BYLAYER" else lt)
        if kind in ("CIRCLE", "ARC"):
            radius = self._length(dxf.radius)
            if radius <= self.tol:
                raise _Skip("degenerate_curve")
            arc = None
            if kind == "ARC":
                sweep = (dxf.end_angle - dxf.start_angle) % 360
                if not math.isfinite(sweep) or sweep == 0:
                    raise _Skip("invalid_arc_span")
                arc = (math.radians(dxf.start_angle % 360), math.radians(sweep))
            self.curves.append(_Curve(h, self._point(dxf.get("center")), radius, layer, role, arc))
            return
        if kind == "LINE":
            points = [self._point(dxf.get("start")), self._point(dxf.get("end"))]
            closed, straight = False, True
        else:
            points = [self._point((x, y, dxf.elevation)) for x, y in entity.get_points("xy")]
            closed, straight = entity.closed, not entity.has_arc
        if len(points) < 2 or (len(points) == 2 and points[0].distance(points[1]) <= self.tol):
            raise _Skip("degenerate_path")
        if len(points) == 2 and not closed and straight:
            self.lines[layer, role].append((h, *points))
        if not straight and (not self.curved_witnesses or
                not self._mixed(entity, h, points, closed, layer, role)):
            self.limits["bulged_path_vertices_only"] += 1
        self.paths.append((h, points, closed, straight))

    def _mixed(self, entity, h, points, closed, layer, role):
        """Index actual spans only, never an arc's chord or implied hole."""
        from .topology_entities import Invalid, Unsupported, bulged
        if entity.has_width:
            return False
        lines, arcs = [], []
        for i, (_, _, value) in enumerate(entity.get_points("xyb")):
            if not closed and i == len(points) - 1:
                break
            a, b = points[i], points[(i+1) % len(points)]
            if a == b or not math.isfinite(value):
                return False
            if not value:
                lines.append((h, a, b))
                continue
            try:
                edge = bulged(complex(*a), complex(*b), value)
            except (Invalid, Unsupported, ArithmeticError):
                return False
            if (edge.center is None or not math.isfinite(abs(edge.center))
                    or not edge.epsilon < self.tol / 4 or edge.radius <= self.tol):
                return False
            center = Vec2(edge.center.real, edge.center.imag)
            start = a if edge.turn > 0 else b
            arcs.append(_Curve(h, center, edge.radius, layer, role,
                               ((start - center).angle, abs(edge.turn))))
        self.embedded_lines.extend(lines)
        self.embedded_arcs.extend(arcs)
        return True


def _positive(value, name):
    if (isinstance(value, bool) or not isinstance(value, Real)
            or not math.isfinite(value) or value <= 0):
        raise ValueError(f"{name} must be a positive finite number")
    return float(value)


def impact_for(report, changed_handles) -> dict:
    """Bounded review set on the original report, before a move or deletion.

    Feature co-members and possible witnesses are context, never new seeds.
    This also works with a JSON round-tripped report, without a live document.
    """
    if isinstance(changed_handles, str):
        changed_handles = [changed_handles]
    changed = set()
    for h in changed_handles:
        if not isinstance(h, str) or not h.strip():
            raise ValueError("Expected non-empty DXF handles")
        changed.add(h.strip().upper())
    affected, linked, context = set(), set(), set()
    for feature in report["features"]:
        group = set(feature["members"]) | set(feature["support"])
        if changed & group:
            affected.add(feature["id"])
            context.update(group - changed)
            linked.update(group & changed)
    direct, indirect, sources = set(), set(), set()
    for dep in report["dependencies"]:
        h, witnesses = dep["dimension"], set(dep["handles"])
        if h in changed:
            sources.update(witnesses - changed)
            linked.add(h)
        if witnesses & changed:
            direct.add(h)
            linked.update(witnesses & changed)
        elif witnesses & context and h not in changed:
            indirect.add(h)
    return dict(changed_handles=sorted(changed), feature_ids=sorted(affected),
                peer_handles=sorted(context), direct_dimensions=sorted(direct),
                peer_dimensions=sorted(indirect), dimension_sources=sorted(sources),
                unlinked_handles=sorted(changed - linked), requires_review=True,
                search_limited=bool(report["summary"]["limits"]))


def infer_features(doc, *, tolerance_mm=0.01, changed_handles=(), mm_per_unit=None,
                   curved_witnesses=False) -> dict:
    """Infer review candidates from actual DXF entities, without mutating doc.

    Pass an ezdxf.readfile() document. Nothing here certifies a reopen, an
    associative link, design intent, or safe edit scope. All lengths are mm.
    Provide mm_per_unit explicitly for unitless or unsupported model units.
    curved_witnesses enables signed, bounded arc and line spans in zero-width
    LWPOLYLINEs. Direct v1 callers retain the vertex-only evidence contract.
    """
    tol = _positive(tolerance_mm, "tolerance_mm")
    code = int(doc.units)
    source = "override" if mm_per_unit is not None else "INSUNITS"
    if mm_per_unit is None:
        mm_per_unit = {code: MM[name] for name, code in INSUNITS.items()}.get(code)
        if mm_per_unit is None:
            raise ValueError("Unknown model units. Supply mm_per_unit explicitly.")
    scale = _positive(mm_per_unit, "mm_per_unit")
    scene = _Scene(doc, scale, tol, curved_witnesses)
    holes = list(circle_patterns(scene))
    eligible = [c for c in scene.curves if c.arc is None and c.role in ("hole", "neutral")]
    holes, ambiguous = rectangular_banks(eligible, holes, tol)
    grouped = {h for f in holes for h in f["members"]}
    features = [*holes, *mirror_patterns(scene, grouped), *line_patterns(scene)]
    features.sort(key=lambda f: f["id"])
    deps = dependencies(scene)
    statuses = Counter(w["status"] for dep in deps for w in dep["witnesses"])
    if statuses["limited"]:
        scene.limits["witness_probes_or_matches"] = statuses["limited"]
    summary = dict(model_entities=scene.count, feature_count=len(features),
                   by_kind=dict(Counter(f["kind"] for f in features)),
                   by_confidence=dict(Counter(f["confidence"] for f in features)),
                   circles=sum(c.arc is None for c in scene.curves),
                   pattern_circles=len(grouped),
                   ungrouped_eligible_circles=len(eligible) - len(grouped),
                   ambiguous_partition_circles=ambiguous,
                   dimensions=len(deps), witnesses=dict(statuses),
                   embedded_arcs=len(scene.embedded_arcs), embedded_lines=len(scene.embedded_lines),
                   ignored=dict(scene.ignored), excluded_geometry=scene.excluded_geometry,
                   limits=dict(scene.limits))
    report = dict(schema="saturncad.semantics.v1", scope="modelspace_xy", requires_review=True,
                  units=dict(insunits=code, mm_per_unit=scale, source=source), tolerance_mm=tol,
                  summary=summary, features=features, dependencies=deps)
    report["impact"] = impact_for(report, changed_handles)
    return report
