"""Read-only cross-sheet association of model witnesses with saved DXF viewports."""
from collections import Counter

from ezdxf.lldxf import const
from ezdxf.math import Vec2

from .detail_views_dxf import (ModelMasks, Overlays, layers, masks, model_shape, paper_layout,
                               read_view)
from .detail_views_geometry import Shape, contains
from .spatial import BoxIndex, candidate_pairs
from .units import INSUNITS, MM


class _Limit(Exception):
    pass


class _Review:
    def __init__(self, tol, budget, max_links):
        self.tol, self.remaining, self.max_links = tol, budget, max_links
        self.layouts, self.viewports, self.links, self.witnesses = [], {}, [], []
        self.counts = Counter(witnesses=0, links=0, multiple_views=0, work_used=0)
        self.results, self.excluded = Counter(), Counter()
        self.required = Counter(met=0, failed=0, unknown=0)
        self.model_masks = None
        self.codes, self.severity = Counter(), Counter()
        self.samples = {level: [] for level in ("error", "coverage", "review")}

    def emit(self, code, severity, **data):
        self.codes[code] += 1
        self.severity[severity] += 1
        if len(self.samples[severity]) < 256:
            self.samples[severity].append(dict(code=code, severity=severity, **data))

    def spend(self, n=1):
        if self.remaining < n:
            raise _Limit
        self.remaining -= n
        self.counts["work_used"] += n

    def finish(self, units):
        findings = [f for group in self.samples.values() for f in group][:256]
        state = ("errors" if self.severity["error"] else "incomplete" if self.severity["coverage"]
                 else "review" if self.severity["review"] else "no_findings")
        views = list(self.viewports.values())
        summary = dict(self.counts, status=state, layouts=len(self.layouts), viewports=len(views),
                       by_state=dict(Counter(v["state"] for v in views)),
                       by_coverage=dict(self.results), required_views=dict(self.required),
                       excluded=dict(self.excluded),
                       by_code=dict(self.codes), by_severity=dict(self.severity),
                       findings=sum(self.codes.values()), findings_omitted=sum(self.codes.values())-len(findings),
                       links_omitted=self.counts["links"] - len(self.links),
                       witnesses_omitted=self.counts["witnesses"] - len(self.witnesses))
        return dict(schema="saturncad.detail_views.v1", scope="modelspace_xy_to_layout",
                    plot_verified=False, requires_review=True, status=state, units=units,
                    tolerance_mm=self.tol, summary=summary, layouts=self.layouts, viewports=views,
                    links=self.links, witnesses=self.witnesses, findings=findings)


def _handle(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a non-empty DXF handle")
    return value.strip().upper()


def _number(x):
    if type(x) not in (float, int) or not 1e-100 < x <= 1e100:
        raise ValueError("Expected a finite positive physical scale or tolerance")
    return float(x)


def _mapping(values, convert):
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ValueError("Expected a mapping keyed by viewport handle")
    result = {_handle(k): convert(v) for k, v in values.items()}
    if len(result) != len(values):
        raise ValueError("Duplicate viewport handle")
    return result


def _scales(view, expected, labels, r):
    info = view.info
    h, height = info["handle"], info["size_mm"][1]
    actual = info["scale_denominator"]
    if h in expected and abs(height * (actual / expected[h] - 1)) > r.tol:
        r.emit("scale_mismatch", "error", viewport=h, expected=expected[h], measured=actual)
    if h in labels:
        key = labels[h]
        if key not in view.overlays.by_handle:
            r.emit("scale_label_unresolved", "coverage", viewport=h, label=key)
            return
    else:
        # A nearby centred ratio is a hint only, never an approved assignment.
        x = view.center.x
        y = view.clip.bounds[1]
        width = min(16., info["size_mm"][0] / 4)
        candidates = []
        for i in view.overlays.label_index.query((x - width, y - 15, x + width, y)):
            r.spend()
            candidates.append(view.overlays.labels[i][0])
            if len(candidates) > 1:
                return
        if not candidates:
            return
        key = candidates[0]
    value = view.overlays.by_handle[key]
    info["scale_label"] = dict(handle=key, denominator=value, explicit=h in labels)
    if abs(height * (actual / value - 1)) > r.tol:
        r.emit("scale_label_mismatch", "error" if h in labels else "review",
               viewport=h, label=key, declared=value, measured=actual, explicit=h in labels)


def _views(doc, table, scale, expected, labels, require_locked, r):
    active = {}
    for layout in doc.layouts:
        if layout.is_modelspace:
            continue
        entities = {e.dxf.handle: e for e in layout}
        vps = [v for v in entities.values() if v.dxftype() == "VIEWPORT" and v.dxf.id != 1]
        sheet = dict(layout=layout.name, viewports=len(vps))
        r.layouts.append(sheet)
        if not vps:
            continue
        try:
            paper = paper_layout(layout)
        except ValueError as exc:
            paper = None
            r.emit(str(exc), "coverage", layout=layout.name)
        if paper:
            overlays = Overlays(entities, table, paper, r.tol)
            sheet.update(paper_mm_per_unit=paper.factor, origin_mm=list(paper.origin),
                         size_mm=list(paper.media[2:]), printable_mm=list(paper.printable),
                         viewports_first=paper.first, mask_count=len(overlays.masks))
            if overlays.unresolved:
                r.emit("unresolved_paper_overlays", "coverage", layout=layout.name,
                       count=len(overlays.unresolved), handles=overlays.unresolved[:8])
        local = []
        for vp in vps:
            r.spend()
            d, h = vp.dxf, vp.dxf.handle
            locked = bool(d.flags & const.VSF_LOCK_ZOOM)
            info = dict(layout=layout.name, handle=h, id=d.id, status=d.status, flags=d.flags,
                        state="unknown", locked=locked, frozen_layers=sorted(vp.frozen_layers),
                        border_layer=d.layer, border_masks=masks(vp, table),
                        clip_handle=d.clipping_boundary_handle, links={})
            r.viewports[h] = info
            if d.status == 0 or d.flags & const.VSF_TURN_VIEWPORT_OFF:
                info["state"] = "off"
                continue
            if not locked:
                r.emit("unlocked_viewport", "error" if require_locked else "review", viewport=h)
            if not paper or scale is None:
                continue
            try:
                view = read_view(vp, info, paper, entities, overlays, scale, r.tol)
            except (ValueError, ArithmeticError) as exc:
                reason = str(exc) if isinstance(exc, ValueError) else "invalid_transform"
                info["reason"] = reason
                invalid = ("missing_or_foreign_clip_boundary", "nonpositive_view_extent")
                severity = "error" if reason in invalid else "coverage"
                r.emit(reason, severity, viewport=h, layout=layout.name)
                continue
            info["state"] = "active"
            active[h] = view
            local.append(view)
            if not contains(paper.media, view.clip.bounds, r.tol):
                r.emit("viewport_outside_sheet", "error", viewport=h, bounds_mm=info["bounds_mm"])
            elif not contains(paper.printable, view.clip.bounds, r.tol):
                r.emit("viewport_outside_printable_area", "review", viewport=h)
            _scales(view, expected, labels, r)
        for i, j in candidate_pairs([v.clip.bounds for v in local]):
            a, b = local[i], local[j]
            r.spend(len(a.clip.points) * len(b.clip.points))
            if a.clip.overlaps(b.clip, r.tol):
                r.emit("viewport_overlap", "review", layout=layout.name,
                       viewports=[a.info["handle"], b.info["handle"]])
    for h in sorted((expected.keys() | labels.keys()) - active.keys()):
        if h not in r.viewports:
            r.emit("missing_viewport", "error", viewport=h)
        else:
            r.emit("scale_unverified", "coverage", viewport=h)
    if not active:
        r.emit("no_active_supported_view", "coverage")
    return active


def _duplicates(views, r):
    for i, j in candidate_pairs([v.model_clip.bounds for v in views]):
        a, b = views[i], views[j]
        r.spend()
        if (a.frozen != b.frozen or abs(a.twist - b.twist) > 1e-8
                or abs(a.ratio / b.ratio - 1) * a.info["size_mm"][1] > r.tol):
            continue
        if a.model_clip.same(b.model_clip, r.tol):
            r.emit("duplicate_detail_candidate", "review",
                   viewports=[a.info["handle"], b.info["handle"]])


def _selections(doc, witnesses):
    if witnesses is None:
        for e in doc.modelspace():
            yield e.dxf.handle, e, None, None, set()
        return
    if not isinstance(witnesses, list):
        raise ValueError("witnesses must be a list")
    seen = set()
    for item in witnesses:
        if isinstance(item, str):
            item = {"handle": item}
        if not isinstance(item, dict) or item.keys() - {"id", "handle", "point_mm", "layer", "required_in"}:
            raise ValueError("Invalid witness fields")
        if ("point_mm" in item) == ("handle" in item):
            raise ValueError("Specify one model handle or point_mm")
        name = item.get("id", item.get("handle"))
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError("Expected a unique non-empty witness id")
        seen.add(name)
        required = item.get("required_in", [])
        if not isinstance(required, list):
            raise ValueError("required_in must list viewport handles")
        required = {_handle(h) for h in required}
        if "handle" in item:
            if "layer" in item:
                raise ValueError("Entity visibility uses the saved layer")
            e = doc.entitydb.get(_handle(item["handle"]))
            if e is None or e.dxf.owner != doc.modelspace().layout_key:
                e = None
            yield name, e, None, None, required
        else:
            p = item["point_mm"]
            layer = item.get("layer")
            if (not isinstance(p, (list, tuple)) or len(p) != 2 or
                    any(type(v) not in (float, int) or not -1e100 <= v <= 1e100 for v in p)
                    or (layer is not None and not isinstance(layer, str))):
                raise ValueError("Expected point_mm [x,y] and an optional layer name")
            yield name, None, Shape((Vec2(p),)), layer, required


def _visibility(view, projected, relation, layer, reasons, r):
    if relation == "outside":
        return "outside", []
    reasons = list(reasons)
    if layer and layer.casefold() in view.frozen:
        reasons.append("viewport_frozen")
    if any(key != "unknown_layer" for key in reasons):
        return "masked", reasons
    if relation == "partial":
        return "partial", []
    if reasons or relation == "boundary":
        curved = any(len(span.control) > 2 for span in projected.spans)
        why = "curve_clip_unresolved" if curved else "clip_boundary_tolerance"
        return "unknown", reasons or [why]
    bounds = projected.bounds()
    if not contains(view.paper.media, bounds, r.tol):
        if (projected.enclosure or projected.spans) and all(
                contains(view.paper.media, (*p, *p), r.tol) for p in projected.points):
            return "unknown", ["curve_enclosure_crosses_sheet"]
        return "off_sheet", ["outside_sheet"]
    if not contains(view.paper.printable, bounds, r.tol):
        return "unknown", ["outside_printable_area"]
    overlays = view.overlays
    for i in overlays.mask_index.query(bounds, r.tol):
        h, mask, definite = overlays.masks[i]
        r.spend(len(mask.points) * projected.cost())
        hit = mask.classify(projected, r.tol, r.spend)
        if hit == "outside":
            continue
        if hit == "inside" and definite:
            return "occluded", [h]
        reasons.extend(["possible_paper_occlusion", h])
    if overlays.unresolved:
        reasons.append("unresolved_paper_overlays")
    return ("unknown", reasons[:8]) if reasons else (relation, [])


def _link(name, h, view, shape, layer, reasons, required, r):
    r.spend(shape.cost() * len(view.clip.points))
    projected = shape.transform(view.project, view.ratio)
    relation = view.clip.classify(projected, r.tol, r.spend)
    if relation == "outside" and not required:
        return None
    state, why = _visibility(view, projected, relation, layer, reasons, r)
    if state == "inside" and r.model_masks:
        blocker = r.model_masks.possible_mask(shape, view, r)
        if blocker:
            state, why = "unknown", ["possible_model_occlusion", blocker]
    ref = view.info["handle"]
    counts = view.info["links"]
    counts[state] = counts.get(state, 0) + 1
    r.counts["links"] += 1
    if len(r.links) < r.max_links:
        r.links.append(dict(witness=name, handle=h, layout=view.info["layout"], viewport=ref,
                            state=state, containment=relation, reasons=why, required=required,
                            paper_bounds_mm=list(projected.bounds()),
                            paper_radius_mm=projected.radius or None,
                            paper_points_mm=[list(p) for p in projected.points[:8]]))
        if projected.ring_point_counts:
            r.links[-1]["ring_point_counts"] = list(projected.ring_point_counts)
    if required and state != "inside":
        r.emit("required_coverage_unknown" if state == "unknown" else "required_witness_not_covered",
               "coverage" if state == "unknown" else "error",
               viewport=ref, witness=name, state=state, reasons=why)
    elif state == "occluded":
        r.emit("paper_wipeout_covers_witness", "review", viewport=ref, witness=name, masks=why)
    elif state == "unknown" and why:
        r.emit("uncertain_coverage", "coverage", viewport=ref, witness=name, reasons=why)
    return state


def _associate(doc, witnesses, table, scale, active, r):
    views = list(active.values())
    if views:
        r.model_masks = ModelMasks(doc.modelspace(), table, scale, r.tol)
    index = BoxIndex(v.model_clip.bounds for v in views)
    unknown = any(v["state"] == "unknown" for v in r.viewports.values())
    margin = max((r.tol / v.ratio for v in views), default=0.)
    for name, entity, shape, layer, required in _selections(doc, witnesses):
        r.counts["witnesses"] += 1
        h, kind, reason = None, "point_mm", None
        reasons = table.get(layer.casefold(), ["unknown_layer"]) if layer else []
        if entity is not None:
            h, kind, layer = entity.dxf.handle, entity.dxftype(), entity.dxf.layer
            reasons = masks(entity, table)
            if scale is None:
                reason = "unknown_units"
            else:
                try:
                    shape, kind = model_shape(entity, scale, r.tol, r.spend)
                    if shape.range_proof == "ezdxf_cubic_fit_hulls":
                        r.emit("spline_fit_reconstructed", "review", witness=name, handle=h)
                    if shape.range_proof == "leader_virtual_strokes_text_anchor":
                        r.emit("leader_proxy_requires_review", "review", witness=name, handle=h)
                except (ValueError, ArithmeticError) as exc:
                    reason = str(exc)
        elif shape is None:
            reason = "missing_model_entity"
        if reason:
            r.excluded[reason] += 1
            if witnesses is not None:
                r.emit(reason, "error" if reason == "missing_model_entity" else "coverage", witness=name)
        states = Counter()
        obligations = Counter()
        for ref in sorted(required):
            if ref not in active:
                state = r.viewports.get(ref, {}).get("state", "missing")
                r.emit("required_view_unavailable", "coverage" if state == "unknown" else "error",
                       witness=name, viewport=ref, state=state)
            elif shape is None:
                state = "missing" if reason == "missing_model_entity" else "unknown"
            else:
                state = _link(name, h, active[ref], shape, layer, reasons, True, r)
            states[state] += 1
            obligations["met" if state == "inside" else "unknown" if state == "unknown" else "failed"] += 1
        r.required.update(obligations)
        if shape is not None:
            for i in index.query(shape.bounds(), margin):
                view = views[i]
                if view.info["handle"] in required:
                    continue
                state = _link(name, h, view, shape, layer, reasons, False, r)
                if state:
                    states[state] += 1
        if states["inside"]:
            outcome = "inside"
        elif reason or unknown or states["unknown"] or not views:
            outcome = "unknown"
        else:
            outcome = next((s for s in ("partial", "occluded", "masked", "off_sheet") if states[s]),
                           "uncovered")
        r.results[outcome] += 1
        if states["inside"] > 1:
            r.counts["multiple_views"] += 1
        if len(r.witnesses) < r.max_links:
            entry = dict(id=name, handle=h, kind=kind, layer=layer, coverage=outcome,
                         by_state=dict(states), required_views=dict(obligations), unresolved=reason)
            if shape is not None:
                entry.update(model_bounds_mm=list(shape.bounds()), point_count=len(shape.points),
                             model_points_mm=[list(p) for p in shape.points[:8]])
                if shape.range_proof:
                    entry["range_proof"] = shape.range_proof
                if shape.ring_point_counts:
                    entry["ring_point_counts"] = list(shape.ring_point_counts)
            r.witnesses.append(entry)
    if r.excluded and witnesses is None:
        r.emit("unresolved_model_entities", "coverage", count=sum(r.excluded.values()))
    if any(r.results[s] for s in ("partial", "uncovered", "off_sheet", "masked")):
        r.emit("no_full_view_for_some_witnesses", "review")


def inspect_views(doc, *, mm_per_unit=None, tolerance_mm=0.01, witnesses=None,
                  expected_scales=None, scale_labels=None, require_locked=False,
                  max_links=2048, max_work=500_000) -> dict:
    """Associate model evidence with saved 2-D orthogonal paper viewports.

    expected_scales maps viewport handles to model/paper physical denominators.
    Explicit point_mm witnesses are WCS millimetres. See references/detail-views.md.
    """
    tol = _number(tolerance_mm)
    if type(require_locked) is not bool or any(type(n) is not int or n < 1 for n in (max_links, max_work)):
        raise ValueError("Expected boolean require_locked and positive integer limits")
    expected, labels = _mapping(expected_scales, _number), _mapping(scale_labels, _handle)
    code = int(doc.units)
    scale = ({n: MM[k] for k, n in INSUNITS.items()}.get(code) if mm_per_unit is None
             else _number(mm_per_unit))
    units = dict(insunits=code, mm_per_unit=scale, source="INSUNITS" if mm_per_unit is None else "override")
    r = _Review(tol, max_work, max_links)
    if scale is None:
        r.emit("unknown_units", "coverage")
    table = layers(doc)
    try:
        active = _views(doc, table, scale, expected, labels, require_locked, r)
        _associate(doc, witnesses, table, scale, active, r)
        _duplicates(list(active.values()), r)
    except _Limit:
        r.emit("work_limit", "coverage", max_work=max_work)
    return r.finish(units)
