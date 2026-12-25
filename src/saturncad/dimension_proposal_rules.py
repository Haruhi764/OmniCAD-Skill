"""Closed request format and planar witness geometry for dimension proposals."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re

from ezdxf.math import Vec2

from . import draft_layout, manifest, omnigb, records, units
from .datum_constraints import Differences


MAX_REQUESTS = 16
MAX_RENDERS = 1024
MAX_REQUEST_BYTES = 65536
MAX_DXF_BYTES = 32 * 1024 * 1024


class ProposalError(ValueError):
    """A failed batch never carries an output manifest or partial placements."""

    def __init__(self, code, **details):
        self.code = code
        self.details = details
        super().__init__(f"{code} {details}")


def require(test, code, **details):
    if not test:
        raise ProposalError(code, **details)


def _object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def _fields(value, required, optional=()):
    require(isinstance(value, dict) and required <= value.keys()
            and not value.keys() - required - set(optional), "request_fields")


def _label(value):
    require(isinstance(value, str) and value.strip() and value.isprintable()
            and len(value.encode("utf-8")) <= 1024, "request_text")
    return value


def _vertices(spec):
    simple = sum(len(spec.get(k, ())) for k in ("points", "control_points", "edges"))
    return simple + sum(len(group) for k in ("rings", "leaders") for group in spec.get(k, ()))


def read_requests(job, requests, drawing):
    """Paths are supplied by callers only. No path is followed from inside JSON."""
    if isinstance(requests, (str, Path)):
        with Path(requests).open("rb") as stream:
            raw = stream.read(MAX_REQUEST_BYTES + 1)
        require(len(raw) <= MAX_REQUEST_BYTES, "request_budget")
        requests = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_object)
    _fields(requests, {"version", "drawing_id", "manifest_sha256", "source", "dimensions"},
            {"input_sha256", "layer"})
    rows = requests["dimensions"]
    require(type(requests["version"]) is int and requests["version"] == 1, "request_version")
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_REQUESTS, "request_count")
    require(len(json.dumps(requests, ensure_ascii=False).encode("utf-8")) <= MAX_REQUEST_BYTES,
            "request_budget")
    _label(requests["source"])
    require(isinstance(job, dict) and job.get("version") == 2 and "sheet" in job
            and "drafting" in job, "job_scope")
    specs = job["entities"]
    require(isinstance(specs, list) and len(specs) <= 2048
            and sum(e["type"] in omnigb.DIMENSIONS for e in specs) <= 128
            and sum(_vertices(e) for e in specs) <= 20000
            and len(json.dumps(job, ensure_ascii=False).encode("utf-8")) <= 4 * 1024 * 1024,
            "model_budget")
    try:
        manifest.validate(job)
    except manifest.InvalidJob as exc:
        raise ProposalError("invalid_manifest", reason=str(exc)[:200]) from exc
    require(requests["drawing_id"] == job["drawing_id"]
            and requests["manifest_sha256"] == records.specification_digest(job), "target_mismatch")
    require(("input_sha256" in requests) == (drawing is not None), "source_binding")
    if drawing is not None:
        require(re.fullmatch("[a-f0-9]{64}", _label(requests["input_sha256"])), "source_binding")
    declared = job["drafting"].get("dimension_layer")
    layer = requests.get("layer", declared)
    require(layer in job["layers"] and (declared is None or layer == declared), "dimension_layer")
    lanes = job["drafting"].get("layout", {}).get("max_lanes", 12)
    require(len(rows) * (2 * lanes + 1) <= MAX_RENDERS, "layout_budget")
    seen = {e["id"].casefold() for e in specs}
    requirements = {r["id"] for r in job["requirements"]}
    for row in rows:
        _fields(row, {"id", "intent", "from", "to", "direction", "nominal_mm", "resolution_mm"})
        key = _label(row["id"])
        require(len(key.encode("utf-8")) <= 200 and key.casefold() not in seen
                and "proposal:" + key not in requirements, "id_conflict", id=key)
        seen.add(key.casefold())
        _label(row["intent"])
        require(row["direction"] in ("horizontal", "vertical", "aligned"), "direction", id=key)
        for side in ("from", "to"):
            ref = row[side]
            _fields(ref, {"entity", "feature"})
            _label(ref["entity"])
            require(ref["feature"] in ("start", "end", "center"), "feature", id=key)
        for field in ("nominal_mm", "resolution_mm"):
            value = row[field]
            require(type(value) in (int, float) and 0 < value <= 1e100, "number", id=key, field=field)
        require(row["resolution_mm"] < 2 * row["nominal_mm"], "unresolved_span", id=key)
    return requests, layer, lanes


@dataclass(frozen=True)
class Span:
    key: str
    a: Vec2
    b: Vec2
    axis: Vec2

    @property
    def length(self):
        return abs((self.b - self.a).dot(self.axis))


def bind(job, row, indexed):
    """Resolve only explicit XDATA IDs, never nearest points or inferred links."""
    points = []
    for side in ("from", "to"):
        ref = row[side]
        entity = indexed.get(ref["entity"])
        feature = ref["feature"]
        kind = "CIRCLE" if feature == "center" else "LINE"
        require(entity is not None and entity.dxftype() == kind, "witness_type", id=row["id"], side=side)
        p = entity.dxf.get(feature)
        require(p.z == 0 and tuple(entity.dxf.extrusion) == (0., 0., 1.), "witness_plane", id=row["id"])
        points.append(Vec2(p))
    a, b = points
    tol = units.model_tolerance(job)
    require(a.distance(b) > tol, "coincident_witnesses", id=row["id"])
    axis = {"horizontal": Vec2(1, 0), "vertical": Vec2(0, 1),
            "aligned": (b - a).normalize()}[row["direction"]]
    span = Span(row["id"], a, b, axis)
    mm = units.MM[job["units"]]
    measured = span.length * mm
    limit = min(job.get("tolerance_mm", .01), row["resolution_mm"] / 2)
    noise = 8 * max(math.ulp(v * mm) for v in (*a, *b, span.length))
    require(math.isfinite(measured) and noise < limit / 32 and span.length > tol
            and measured > row["resolution_mm"] / 2, "unresolved_span", id=span.key)
    require(abs(measured - row["nominal_mm"]) <= limit + 8 * math.ulp(measured),
            "nominal_conflict", id=span.key, measured_mm=measured, limit_mm=limit)
    return span


def missing_spans(job, rows, indexed):
    known = []
    for key, entity in indexed.items():
        if entity.dxftype() == "DIMENSION" and entity.dimtype in (0, 1):
            a, b = Vec2(entity.dxf.defpoint2), Vec2(entity.dxf.defpoint3)
            axis = (b - a).normalize() if entity.dimtype else Vec2.from_deg_angle(entity.dxf.angle)
            known.append(Span(key, a, b, axis))
    tol = units.model_tolerance(job)
    spans = []
    for row in rows:
        span = bind(job, row, indexed)
        for other in known:
            # Opposite directions describe the same projection. Equal lengths at
            # different stations are insufficient evidence of duplication.
            if abs(span.axis.det(other.axis)) * max(span.length, other.length) > tol:
                continue
            for a, b in ((other.a, other.b), (other.b, other.a)):
                da, db = span.a - a, span.b - b
                if max(da.magnitude, db.magnitude) <= tol:
                    raise ProposalError("equivalent_dimension", id=span.key, existing=other.key)
                if max(abs(da.dot(span.axis)), abs(db.dot(span.axis))) <= tol:
                    raise ProposalError("ambiguous_stations", id=span.key, existing=other.key)
        known.append(span)
        spans.append(span)
    _check_networks(job, spans, rows)
    return spans


def _check_networks(job, spans, rows):
    # Only identical (entity, feature) references connect equations. Compare
    # signed residuals instead of summing large absolute coordinates.
    networks = {}
    tol = job.get("tolerance_mm", .01)
    for span, row in sorted(zip(spans, rows), key=lambda pair: (pair[0].length, pair[0].key)):
        axis = span.axis if tuple(span.axis) > (0., 0.) else -span.axis
        net = networks.setdefault(tuple(axis), Differences())
        a, b = [(row[k]["entity"], row[k]["feature"]) for k in ("from", "to")]
        if (span.b - span.a).dot(axis) < 0:
            a, b = b, a
        error = row["nominal_mm"] - span.length * units.MM[job["units"]]
        implied = net.difference(a, b, error)
        require(implied is None or abs(implied - error) <= tol, "nominal_cycle", id=span.key)
    for net in networks.values():
        for _, _, drift in net.extremes():
            require(drift <= tol, "nominal_path", drift_mm=drift)


def _supports(row, indexed):
    for side in ("from", "to"):
        entity = indexed[row[side]["entity"]]
        if entity.dxftype() == "CIRCLE":
            yield Vec2(entity.dxf.center), entity.dxf.radius
        else:
            yield Vec2(entity.dxf.start), 0.
            yield Vec2(entity.dxf.end), 0.


def _seed(job, span, supports):
    scale = units.viewport_scale(job)
    style = omnigb.style(job)
    normal = span.axis.orthogonal()
    pitch = style["lane_pitch"] * scale
    gap = style["dimexo"] * scale
    distances = [(p - span.a).dot(normal) + s * r for p, r in supports for s in (-1, 1)]
    dy = (span.b - span.a).dot(normal)
    hi = max(max(distances) + pitch, max(0., dy) + gap + scale)
    lo = min(min(distances) - pitch, min(0., dy) - gap - scale)
    region = draft_layout.view_region(job)

    def score(offset):
        ends = [span.a + normal * offset, span.b + normal * (offset - dy)]
        fits = draft_layout.inside(draft_layout.bounds_points(ends), region, 0.)
        return not fits, abs(offset) + abs(offset - dy)

    return list(span.a + normal * min((hi, lo), key=score))


def append_specs(job, requests, layer, indexed, spans):
    """Modify a private working copy. No old dimension may inherit a new gap."""
    rows = requests["dimensions"]
    request_digest = records.specification_digest(requests)
    supports = [list(_supports(row, indexed)) for row in rows]
    radius = max(r for group in supports for _, r in group)
    style = omnigb.style(job)
    scale = units.viewport_scale(job)
    if radius and radius + units.model_tolerance(job) >= style["dimexo"] * scale:
        require("dimexo" not in job["drafting"].get("style", {})
                and not any(e["type"] in omnigb.DIMENSIONS for e in job["entities"]),
                "fixed_extension_gap")
        job["drafting"].setdefault("style", {})["dimexo"] = radius / scale + style["dimexo"]
    display_mm = units.MM[job.get("display_units", job["units"])]
    seeds = []
    for row, span, group in zip(rows, spans, supports):
        precision = next((n for n in range(style["dimdec"], 9)
                          if display_mm * 10.**-n <= row["resolution_mm"]), None)
        require(precision is not None, "display_precision", id=span.key)
        base = _seed(job, span, group)
        seeds.append(base)
        spec = dict(id=span.key, layer=layer, source=requests["source"], start=list(span.a),
                    end=list(span.b), base=base, expected=span.length, dimdec=precision)
        if row["direction"] == "aligned":
            spec["type"] = "aligned_dimension"
        else:
            spec.update(type="linear_dimension", angle=0 if row["direction"] == "horizontal" else 90)
        job["entities"].append(spec)
        ids = [row[s]["entity"] for s in ("from", "to")] + [span.key]
        # Bind the independent intent (including resolution) to a new, pending
        # visual review. Never inherit a previous requirement's acceptance.
        job["requirements"].append(dict(id="proposal:" + span.key, scope="required", visual=True,
            statement=row["intent"], source=requests["source"], entities=list(dict.fromkeys(ids)),
            proposal_sha256=request_digest))
    return seeds
