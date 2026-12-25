"""Bounded, review-only single-viewport proposals from an explicit SaturnCAD job."""
from collections import Counter, defaultdict
from copy import deepcopy
from math import isclose, isfinite

from . import dimensions, draft_audit, draft_layout, dxf, manifest, omnigb, records, units


# HP publishes US dimensions in inches. Retain those dimensions as the source
# of truth, including where a vendor's displayed metric equivalent is rounded.
SOURCES = {
    "media": "https://support.hp.com/hr-en/document/bpq04022",
    "metric_examples": ("https://www.eit.edu.au/resources/best-practice-in-process-electrical-"
                        "and-instrumentation-drawings-and-documentation/"),
    "us_examples": ("https://nebraska.edu/-/media/projects/unca/offices-policies/business-and-finance-office/"
                    "design-guidelines/cad/cad-drafting-standards.pdf#page=7"),
}
_INCHES = {
    "ANSI": {"A": (11, 8.5), "B": (17, 11), "C": (22, 17), "D": (34, 22),
             "E": (44, 34), "F": (40, 28)},
    "ARCH": {"A": (12, 9), "B": (18, 12), "C": (24, 18), "D": (36, 24),
             "E": (48, 36), "E1": (42, 30), "E2": (38, 26), "E3": (39, 27)},
}
_MEDIA = {"ISO": omnigb.PAPER_MM, **_INCHES}
# Search policy, not a claim of compliance with a drafting standard.
_METRIC = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000)
_US = (1, 2, 4, 8, 12, 16, 24, 32, 48, 64, 96, 120, 128, 192, 240, 360, 480, 600, 720, 1200)
_METRIC_EXAMPLES = {5, 10, 20, 50, 100, 200}
_SHEET_FIELDS = {"paper_units", "size_mm", "scale_denominator", "view_center", "left_margin",
                 "edge_margin", "include_title_block", "include_frame", "architectural_ticks"}
_ANNOTATIONS = {"TEXT", "MTEXT", "MULTILEADER", "LEADER", "DIMENSION"}
_MAX_TRIALS = 40


class _Reject(Exception):
    def __init__(self, code, **details):
        self.code, self.details = code, details


def _options(values, name, allowed):
    if isinstance(values, str):
        values = [values]
    if (not isinstance(values, (tuple, list)) or not 1 <= len(values) <= len(allowed)
            or any(not isinstance(v, str) or v not in allowed for v in values)):
        raise ValueError(f"Invalid {name}")
    return tuple(dict.fromkeys(values))


def _positive(value, name):
    try:
        return manifest.number(value, name, 0)
    except OverflowError as exc:
        raise ValueError(f"Non-finite {name}") from exc


def _scale(n):
    n = _positive(n, "scale denominator")
    if not .01 <= n <= 1_000_000:
        raise ValueError("Scale denominator outside the supported search range")
    return n


def _input(job):
    entities = job.get("entities")
    if not isinstance(entities, list) or not entities:
        raise ValueError("Sheet proposals require model entities")
    if "scale_denominator" in job or "paper_units" in job or "size_mm" in job:
        raise ValueError("Physical sheet constraints belong in job.sheet")
    if any(name not in job for name in ("drawing_id", "title", "layers", "requirements")):
        raise ValueError("A proposal requires a complete model manifest except for sheet")
    if (type(job.get("version")) is not int or job["version"] not in (1, 2)
            or not isinstance(job.get("drafting", {}), dict)
            or not isinstance(job.get("units"), str) or job["units"] not in units.MM):
        raise ValueError("Expected a supported manifest version, model units and drafting options")
    if len(entities) > 2000:
        raise ValueError("Sheet search supports up to 2000 entities")
    if any(not isinstance(e, dict) or not isinstance(e.get("type"), str) for e in entities):
        raise ValueError("Expected typed manifest entities")
    kinds = Counter(e["type"] for e in entities)
    if sum(kinds[k] for k in omnigb.DIMENSIONS) > 80:
        raise ValueError("Sheet search supports up to 80 dimensions")
    if sum(kinds[k] for k in ("text", "mtext", "mleader", "leader")) > 250:
        raise ValueError("Sheet search supports up to 250 text and leader entities")
    # Count nested points/rings and text as well as top-level entities.
    pending = [(job, 0)]
    count = chars = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if isinstance(item, str):
            chars += len(item)
        if isinstance(item, (dict, list, tuple)):
            if depth >= 24 or count + len(pending) + len(item) > 60000:
                raise ValueError("Manifest exceeds the sheet search complexity limit")
            children = item.values() if isinstance(item, dict) else item
            pending.extend((v, depth+1) for v in children)
        if chars > 500000:
            raise ValueError("Manifest text exceeds the sheet search limit")
    sheet = job.get("sheet", {})
    if not isinstance(sheet, dict) or set(sheet) - _SHEET_FIELDS:
        raise ValueError("Use supported sheet fields with physical size_mm and margins in mm")
    for key in ("include_frame", "include_title_block", "architectural_ticks"):
        if key in sheet and type(sheet[key]) is not bool:
            raise ValueError(f"sheet.{key} must be boolean")
    for key in ("left_margin", "edge_margin"):
        if key in sheet:
            _positive(sheet[key], key)
    if "size_mm" in sheet:
        if min(manifest.point(sheet["size_mm"], "sheet.size_mm")) <= 0:
            raise ValueError("Expected a positive sheet.size_mm")
    if "view_center" in sheet:
        manifest.point(sheet["view_center"], "sheet.view_center")
    if "scale_denominator" in sheet:
        _scale(sheet["scale_denominator"])
    return deepcopy(job)


def _formats(job, families, papers, orientations, paper_units):
    sheet = job.get("sheet", {})
    fixed = job.get("drafting", {}).get("paper")
    if fixed is not None and (not isinstance(fixed, str) or fixed not in omnigb.PAPER_MM):
        raise ValueError("drafting.paper requires an ISO A0–A4 code")
    if paper_units not in (None, "mm", "in") or sheet.get("paper_units", "mm") not in ("mm", "in"):
        raise ValueError("Paper units must be mm or in")
    if "paper_units" in sheet and paper_units and sheet["paper_units"] != paper_units:
        raise ValueError("Requested paper units conflict with sheet.paper_units")
    selected = sheet.get("paper_units", paper_units)
    if job["version"] == 1 and selected == "in":
        raise ValueError("Use manifest v2 for inch paper space")
    families = _options(families, "families", _MEDIA)
    orientations = _options(orientations, "orientations", ("landscape", "portrait"))
    names = {f"{fam} {code}" for fam in _MEDIA for code in _MEDIA[fam]}
    if papers is not None:
        filters = _options(papers, "papers", names | omnigb.PAPER_MM.keys())
        names = {f"ISO {s}" if s in omnigb.PAPER_MM else s for s in filters}
    for family in families:
        iso = family == "ISO"
        unit = selected or ("mm" if iso or job["version"] == 1 or "size_mm" in sheet else "in")
        for code, source in _MEDIA[family].items():
            name = f"{family} {code}"
            if name not in names or fixed and name != f"ISO {fixed}":
                continue
            for orientation in orientations:
                wh = source if orientation == "landscape" else source[::-1]
                size = list(wh) if iso else [n*254/10 for n in wh]
                if "size_mm" in sheet and any(abs(a-b) > 1e-7 for a, b in zip(sheet["size_mm"], size)):
                    continue
                spec = {"size_mm": size, "paper_units": unit, **sheet}
                yield {"paper": name, "family": family, "orientation": orientation,
                       "sheet": spec, "source_size": list(wh), "source_units": "mm" if iso else "in"}


def _box(entities, factor=1.):
    points = draft_layout.bounds(entities)
    if points is None:
        raise _Reject("unmeasurable_geometry")
    bounds = [value*factor for p in points for value in p]
    if not all(map(isfinite, bounds)):
        raise _Reject("nonfinite_bounds")
    return bounds


def _union(a, b):
    if a is None:
        return b
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _model(doc, trial, *, readback=False):
    """Measure placed ink including native dimension blocks, excluding DEFPOINTS."""
    raw = geometry = None
    weights, heights, dims = {}, [], []
    for key, entity in dxf.indexed(doc.modelspace()).items():
        kind = entity.dxftype()
        if kind == "TOLERANCE":
            raise _Reject("unsupported_tolerance_frame", id=key)
        parts = draft_layout.annotation_parts(entity)
        bounds = _box(parts)
        raw = _union(raw, bounds)
        if kind not in _ANNOTATIONS:
            geometry = _union(geometry, bounds)
        weight = doc.layers.get(entity.dxf.layer).dxf.lineweight
        weights[weight] = _union(weights.get(weight), bounds)
        for part in parts:
            if part.dxftype() in draft_layout.TEXT_TYPES:
                if draft_layout.font_problem(doc, part):
                    raise _Reject("unmeasurable_model_font", id=key)
                heights.append(part.dxf.char_height if part.dxftype() == "MTEXT" else part.dxf.height)
        if kind == "DIMENSION":
            measured = entity.get_measurement()
            if not isinstance(measured, (int, float)) or not isfinite(measured):
                raise _Reject("unmeasurable_dimension", id=key)
            sample = {"id": key, "value": measured, "units": "degrees" if entity.dimtype == 5 else trial["units"]}
            if readback and len(dims) < 8 and entity.dimtype in (0, 1):
                cache = dimensions.cache_evidence(entity, units.model_tolerance(trial))
                if cache is not None:
                    sample.update(display_units=trial.get("display_units", trial["units"]),
                                  cached_display=cache["cached_display"], display_expected=cache["display_expected"])
            dims.append(sample)
    if raw is None:
        raise _Reject("empty_model")
    return {"bounds": raw, "geometry": geometry, "weights": weights, "dimensions": dims,
            "min_text": min(heights, default=None)}


def _ink(model, factor):
    # The lineweight is in hundredths of a physical millimetre. Only expand
    # the corresponding layer group, even when drawing units are feet.
    ink = None
    for weight, (l, b, r, t) in model["weights"].items():
        radius = weight / (200*factor)
        ink = _union(ink, [l-radius, b-radius, r+radius, t+radius])
    return ink


def _project(ink, origin, center, size, factor):
    left, bottom = center[0]-size[0]/2, center[1]-size[1]/2
    right, top = left+size[0], bottom+size[1]
    x, y, u, v = [center[i % 2] + (value-origin[i % 2])*factor for i, value in enumerate(ink)]
    gaps = [x-left, y-bottom, right-u, top-v]
    if not all(map(isfinite, gaps)):
        raise _Reject("nonfinite_projection")
    return {"viewport_bounds_mm": [left, bottom, right, top], "ink_bounds_mm": [x, y, u, v],
            "clearance_mm": gaps, "min_clearance_mm": min(gaps),
            "min_clearance_fraction": min(gap/size[i % 2] for i, gap in enumerate(gaps)),
            "axis_use": [(u-x)/size[0], (v-y)/size[1]]}


def _title(doc, page, mm, viewport, text_limit):
    """Measure the actual two title cells and text, independently of fit math."""
    lines = list(page.query("LINE"))
    if not lines:
        return None
    divider = lines[0].dxf.start.y*mm
    box = _box([list(page.query("LWPOLYLINE"))[-1]], mm)
    if box[3] > viewport[1] + 1e-7:
        raise _Reject("title_intersects_view")
    rows = []
    for text in page.query("TEXT"):
        if draft_layout.font_problem(doc, text):
            raise _Reject("unmeasurable_title_font")
        height = text.dxf.height*mm
        if height < text_limit - 1e-9:
            raise _Reject("title_text_too_small", measured_mm=height, required_mm=text_limit)
        x, y, u, v = _box([text], mm)
        b, t = (box[1], divider) if text.dxf.insert.y*mm < divider else (divider, box[3])
        spare = min(x-box[0], y-b, box[2]-u, t-v)
        if spare < 0:
            raise _Reject("title_overflow", overrun_mm=-spare)
        rows.append({"text_bounds_mm": [x, y, u, v], "height_mm": height, "cell_min_clearance_mm": spare})
    return {"bounds_mm": box, "viewport_gap_mm": viewport[1]-box[3], "rows": rows}

def _trial(job, page, denominator, center):
    return {**job, "sheet": {"scale_denominator": denominator, "view_center": center, **page["sheet"]}}


def _preflight(job, page, denominator, model, clearance, text_limit):
    factor = units.MM[job["units"]] / denominator
    ink = _ink(model, factor)
    center = [(ink[0]+ink[2])/2, (ink[1]+ink[3])/2]
    trial = _trial(job, page, denominator, center)
    sheet = trial["sheet"]
    if sheet.get("include_title_block", True) and float(f"{denominator:g}") != denominator:
        raise _Reject("scale_rounded_in_title")
    if model["min_text"] is not None and model["min_text"]*factor < text_limit - 1e-9:
        raise _Reject("text_too_small", measured_mm=model["min_text"]*factor, required_mm=text_limit)
    vp, size = dxf.sheet_geometry(sheet)
    projected = _project(ink, sheet["view_center"], vp, size, factor)
    if projected["min_clearance_mm"] < clearance - 1e-9:
        raise _Reject("insufficient_clearance", clearance_mm=projected["clearance_mm"],
                      shortfall_mm=clearance-projected["min_clearance_mm"])
    w, h = sheet["size_mm"]
    return {**page, "sheet": sheet, "scale_denominator": denominator, "area_mm2": w*h,
            "min_clearance_fraction": projected["min_clearance_fraction"]}


def _audit(doc, trial):
    result = dxf.audit(doc, trial)
    findings = result.get("drafting", {}).get("findings", [])
    if "drafting" not in trial and any(k in _ANNOTATIONS for k in result["entity_types"]):
        # Inspect the *already rendered* unprofiled document. The profile key
        # only selects the catalog metadata of inspect(), never a drawing style.
        probe = {**trial, "drafting": {"profile": "mechanical"}}
        findings = draft_audit.inspect(doc, probe, dxf.indexed(doc.modelspace()))["findings"]
    blockers = sorted({item["check"] for item in findings if item["severity"] in ("A", "B")})
    if not records.clean(result) or blockers:
        failed = [name for name in ("sheet_errors", "entity_errors", "duplicates", "possible_text_overlaps",
                  "layers_bad", "unexpected_ids", "untagged_model_entities", "audit_errors", "audit_fixes",
                  "internal_notes") if result.get(name)]
        if not result.get("units_match", result["units_mm"]):
            failed.append("model_units")
        if not result.get("measurement_match", True):
            failed.append("measurement_system")
        conflicts = [{k: i[k] for k in ("check", "id", "ids") if k in i} for i in findings
                     if i["severity"] in ("A", "B")][:5]
        raise _Reject("audit_conflict", checks=failed+blockers,
                      entity_ids=list(result["entity_errors"])[:5], sheet_errors=result["sheet_errors"][:5],
                      layout_conflicts=conflicts)
    return sorted({item["check"] for item in findings if item["severity"] == "C"
                   and ("drafting" in trial or item["check"] != "standard_clause_review")})


def _verify(job, row, clearance, text_limit):
    """Read back a fresh drawing for the exact sheet, center, unit and scale."""
    trial = {**job, "sheet": row["sheet"]}
    doc = dxf.build(trial)
    page = doc.layouts.get(dxf.LAYOUT)
    views = [v for v in page.query("VIEWPORT") if v.dxf.layer == dxf.VIEW_LAYER]
    if len(views) != 1 or min(views[0].dxf.view_height, views[0].dxf.width, views[0].dxf.height) <= 0:
        raise _Reject("invalid_viewport")
    v = views[0].dxf
    paper_mm = units.paper_mm_per_unit(row["sheet"])
    center = [v.center.x*paper_mm, v.center.y*paper_mm]
    size = [v.width*paper_mm, v.height*paper_mm]
    custom = v.height / v.view_height
    factor = custom*paper_mm
    denominator = units.MM[job["units"]] / factor
    if not isclose(denominator, row["scale_denominator"], rel_tol=1e-10):
        raise _Reject("viewport_scale_mismatch", measured=denominator)
    model = _model(doc, trial, readback=True)
    projected = _project(_ink(model, factor), v.view_center_point, center, size, factor)
    if projected["min_clearance_mm"] < clearance - 1e-9:
        raise _Reject("readback_clearance", clearance_mm=projected["clearance_mm"])
    title = _title(doc, page, paper_mm, projected["viewport_bounds_mm"], text_limit)
    text_mm = None if model["min_text"] is None else model["min_text"]*factor
    if text_mm is not None and text_mm < text_limit - 1e-9:
        raise _Reject("readback_text_height", measured_mm=text_mm)
    reviews = _audit(doc, trial)
    w, h = row["sheet"]["size_mm"]
    x, y, u, t = projected["ink_bounds_mm"]
    all_ink = projected["ink_bounds_mm"]
    decorations = [e for e in page if e.dxftype() != "VIEWPORT"]
    if decorations:
        border = doc.layers.get("_SATURNCAD_FRAME").dxf.lineweight / 200
        a, b, c, d = _box(decorations, paper_mm)
        all_ink = _union(all_ink, [a-border, b-border, c+border, d+border])
    a, b, c, d = all_ink
    if min(a, b, w-c, h-d) < -1e-9:
        raise _Reject("ink_outside_paper")
    geom = model["geometry"]
    span = [(geom[i+2]-geom[i])*factor for i in (0, 1)] if geom else None
    return {**row, **projected, "sheet": deepcopy(row["sheet"]),
            "viewport_size_mm": size, "viewport_center_mm": center,
            "viewport_custom_scale": custom, "view_height_model": v.view_height,
            "paper_mm_per_model_unit": factor, "sheet_to_ink_mm": [x, y, w-u, h-t],
            "paper_whitespace_mm": [a, b, w-c, h-d], "geometry_size_mm": span,
            "model_bounds": model["bounds"], "geometry_bounds": model["geometry"],
            "min_model_text_on_paper_mm": text_mm, "title_block": title,
            "native_dimension_count": len(model["dimensions"]),
            "dimension_samples": model["dimensions"][:8], "review_items": reviews,
            "review_required": True}


def _rank(rows, verified):
    # Only a successful readback may displace alternatives to the second pass.
    # A rejected small sheet must not hide a larger one at the same scale.
    rows.sort(key=lambda r: (r["scale_denominator"], r["area_mm2"], -r["min_clearance_fraction"]))
    alternatives = []
    for row in rows:
        if not verified or row["area_mm2"] < verified[-1]["area_mm2"]:
            yield row
        else:
            alternatives.append(row)
    yield from alternatives


def _scales(sheet, scales):
    fixed = sheet.get("scale_denominator")
    if scales is not None:
        if not isinstance(scales, (list, tuple)) or not 1 <= len(scales) <= 24:
            raise ValueError("Supply one to 24 scale denominators")
        scales = sorted({_scale(x) for x in scales})
    if fixed is not None:
        if scales is not None and fixed not in scales:
            raise ValueError("Requested scales conflict with the explicit scale_denominator")
        return [fixed], "manifest"
    return scales, "requested" if scales is not None else "project_preset"


def propose_sheets(job, *, families=("ISO", "ANSI", "ARCH"), papers=None, scales=None,
                   orientations=("landscape", "portrait"), paper_units=None, clearance_mm=5.,
                   min_text_mm=1.8, limit=5, mode="design"):
    """Propose single-view sheets without moving entities or replacing explicit constraints.

    Values in scales are physical scale denominators. An absent or partial
    sheet is allowed. Only the proposed sheet field is returned per candidate.
    """
    if not isinstance(job, dict):
        raise ValueError("Expected an SaturnCAD manifest")
    report = {"state": "not_applicable", "candidates": [], "review_required": True,
              "drawing_accepted": False, "sources": dict(SOURCES), "paper_source": "media"}
    if (mode != "design" or job.get("mode", "design") != "design"
            or job.get("replica") or job.get("reproduction")):
        return {**report, "reason": "preserve_original_layout"}
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("Expected a candidate limit from 1 to 10")
    clearance = manifest.number(clearance_mm, "clearance_mm")
    text_limit = _positive(min_text_mm, "min_text_mm")
    if clearance < 0:
        raise ValueError("Clearance must be nonnegative")
    job = _input(job)
    sheet = job.get("sheet", {})
    chosen_scales, source = _scales(sheet, scales)
    pages = list(_formats(job, families, papers, orientations, paper_units))
    if not pages:
        return {**report, "reason": "paper_constraints_conflict"}
    if all(k in sheet for k in ("scale_denominator", "size_mm", "view_center")):
        return {**report, "reason": "sheet_already_defined"}

    failures, examples = Counter(), {}
    search = {"paper_orientations": len(pages), "model_builds": 0, "combinations": 0,
              "readbacks": 0, "readback_budget": _MAX_TRIALS, "budget_exhausted": False}
    report.update(model_units=job["units"], scale_source=source, fixed_fields=sorted(sheet),
                  declared_paper=job.get("drafting", {}).get("paper"),
                  clearance_mm=clearance, min_text_mm=text_limit, search=search,
                  rejection_counts=failures, rejection_examples=examples)

    def reject(page, n, problem):
        code = problem.code
        failures[code] += 1
        example = {"paper": page["paper"], "orientation": page["orientation"],
                   "scale_denominator": n, **problem.details}
        if code not in examples or example.get("shortfall_mm", 0) < examples[code].get("shortfall_mm", 0):
            examples[code] = example

    groups = defaultdict(list)
    for page in pages:
        # Same usable-area floor as manifest.validate, even without decoration.
        l, b, r, t = dxf.plotsize(page["sheet"])
        if r-l < 180 or t-b < 115:
            reject(page, None, _Reject("sheet_below_manifest_minimum",
                   usable_mm=[r-l, t-b], deficit_mm=[max(0, 180-r+l), max(0, 115-t+b)]))
            continue
        for n in chosen_scales or (_METRIC if page["family"] == "ISO" else _US):
            groups[n].append(page)

    dynamic = any(e["type"] in omnigb.DIMENSIONS or e["type"] == "leader" for e in job["entities"])
    rows, model = [], None
    for n, formats in sorted(groups.items()):
        search["combinations"] += len(formats)
        if dynamic or model is None:
            trial = _trial(job, formats[0], n, [0., 0.])
            search["model_builds"] += 1
            try:
                model = _model(dxf.build(trial), trial)
            except _Reject as exc:
                for page in formats:
                    reject(page, n, exc)
                if not dynamic:
                    break
                continue
        for page in formats:
            try:
                row = _preflight(job, page, n, model, clearance, text_limit)
            except _Reject as exc:
                reject(page, n, exc)
                continue
            if source == "project_preset":
                if page["family"] == "ISO" and n in _METRIC_EXAMPLES:
                    row["scale_example"] = "metric_examples"
                elif page["family"] != "ISO" and n in _US and n > 2:
                    row["scale_example"] = "us_examples"
            rows.append(row)
    search["fit_before_readback"] = len(rows)
    for row in _rank(rows, report["candidates"]):
        if len(report["candidates"]) == limit:
            break
        if search["readbacks"] >= _MAX_TRIALS:
            search["budget_exhausted"] = True
            break
        search["readbacks"] += 1
        try:
            candidate = _verify(job, row, clearance, text_limit)
            choices = report["candidates"]
            candidate["rank"] = 1 + len(choices)
            if not choices:
                candidate["reason"] = "largest_verified_scale"
            else:
                saving = choices[0]["area_mm2"] - candidate["area_mm2"]
                candidate["area_saved_vs_first_mm2"] = saving
                candidate["reason"] = "smaller_sheet" if saving > 0 else "alternative_fit"
            choices.append(candidate)
        except _Reject as exc:
            reject(row, row["scale_denominator"], exc)
    report["rejection_counts"] = dict(failures)
    report["state"] = ("review_required" if report["candidates"] else
                       "search_limit" if search["budget_exhausted"] else "no_fit")
    return report
