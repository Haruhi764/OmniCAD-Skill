"""All-or-nothing, review-only proposals for missing native XY dimensions."""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ezdxf.lldxf.const import DXFError
from ezdxf.math import Vec2

from . import datum, dimensions, draft_layout, dxf, fidelity, omnigb, records, units
from .dimension_proposal_rules import (
    MAX_DXF_BYTES, MAX_RENDERS, ProposalError, append_specs, bind, missing_spans,
    read_requests, require,
)

__all__ = ["ProposalError", "propose", "verify_readback"]


def _read(path, expected=None):
    path = Path(path)
    require(path.is_file(), "missing_drawing")
    require(path.stat().st_size <= MAX_DXF_BYTES, "drawing_budget")
    if expected is not None:
        require(records.digest(path) == expected, "source_digest")
    doc, snapshot = fidelity.read_snapshot(path)
    require(expected is None or snapshot["sha256"] == expected, "source_digest")
    return doc, snapshot


def _roundtrip(job, path):
    dxf.save_new(dxf.build(job), path)
    return _read(path)


def _creation_stamp(doc):
    meta = doc.rootdict.get("EZDXF_META")
    if meta is not None and meta.dxftype() == "DICTIONARY":
        stamp = meta.get("CREATED_BY_EZDXF")
        if (stamp is not None and stamp.dxftype() == "DICTIONARYVAR"
                and stamp.dxf.owner == meta.dxf.handle
                and re.fullmatch(r"[\d.]+ @ \d{4}-\d\d-\d\dT[\d:.+-]+", stamp.dxf.value)):
            return stamp.dxf.handle
    return None


def _check_rebuild(reference, observed, stage):
    """Compare two builds of the SAME job, including layout, blocks and caches."""
    doc, wanted = reference
    actual_doc, actual = observed
    stamp = _creation_stamp(doc)
    allowed = {stamp: ["attr.value"]} if stamp and stamp == _creation_stamp(actual_doc) else {}
    # CLASS records have no handles and ezdxf emits some in set iteration
    # order. Compare their complete multiset, never reorder entity records.
    def classes(snapshot):
        return sorted(v for k, v in snapshot["raw_tags"].items() if k.startswith("CLASSES:CLASS:@"))

    require(classes(wanted) == classes(actual), "class_records", stage=stage)

    # ezdxf.new assigns a fresh drawing GUID. Do not relax fidelity's general
    # comparison policy for edits within an existing drawing.
    def independent(snapshot):
        header = dict(snapshot["header"])
        guid = header.pop("$FINGERPRINTGUID")
        value = guid[0][0][1]
        require(guid == [[[2, value]]] and re.fullmatch(
                r"\{[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}\}", value),
                "drawing_guid", stage=stage)
        raw = {k: v for k, v in snapshot["raw_tags"].items() if not k.startswith("CLASSES:CLASS:@")}
        return snapshot | {"header": header, "raw_tags": raw}

    delta = fidelity.compare(independent(wanted), independent(actual), allowed)
    require(delta["observed_field_scope_clear"], "rebuild_mismatch", stage=stage,
            changed=delta["changed_entities_by_type"], headers=delta["header_changes"][:8],
            drift=len(delta["unresolved_tag_drift"]))


def _audit(doc, job, stage):
    result = dxf.audit(doc, job)
    findings = result["drafting"]["findings"]
    # Existing dimensions are fixed ink. A new placement cannot repair a
    # known conflict on an old dimension, including a declared layer mismatch.
    dimension_ids = {e["id"] for e in job["entities"] if e["type"] in omnigb.DIMENSIONS}
    blockers = [f["check"] for f in findings if f["severity"] == "A" or
                (f["severity"] == "B" and (f.get("id") in dimension_ids
                 or dimension_ids.intersection(f.get("ids", ()))))]
    flags = ("unexpected_ids", "untagged_model_entities", "layers_bad", "sheet_errors",
             "duplicates", "possible_text_overlaps", "audit_errors", "audit_fixes", "internal_notes")
    require(records.clean(result) and not blockers, "drawing_check", stage=stage,
            checks=blockers[:10], entities=list(result["entity_errors"])[:10],
            problems=[name for name in flags if result.get(name)])
    report = datum.inspect_datums(doc, tolerance_mm=job.get("tolerance_mm", .01))
    require(report["status"] not in ("errors", "incomplete"), "datum_check", stage=stage,
            findings=report["summary"]["by_code"])
    return {"checks_clear": True, "datum": report["summary"],
            "review_checks": sorted({f["check"] for f in findings})}


def _original_digest(original, indexed, snapshot):
    """Compare exact raw model records, including original dimension graphics."""
    rows = []
    for spec in original["entities"]:
        key = spec["id"]
        entity = indexed[key]
        # The general drafting audit uses the job tolerance. Neither toleranced
        # agreement nor identical drift on both writes proves the input feature.
        if spec["type"] in ("circle", "line"):
            fields = ("center",) if spec["type"] == "circle" else ("start", "end")
            require(all(tuple(entity.dxf.get(k)) == (*spec[k], 0.) for k in fields)
                    and (spec["type"] != "circle" or entity.dxf.radius == spec["radius"]),
                    "original_geometry", id=key)
        parts = [("ENTITIES", entity)]
        if entity.dxftype() == "DIMENSION":
            block = entity.get_geometry_block()
            require(block is not None, "dimension_block", id=key)
            parts.extend(("BLOCKS", p) for p in block)
        for section, part in parts:
            token = f"{section}:{part.dxftype()}:{part.dxf.handle}"
            require(token in snapshot["raw_tags"], "untracked_geometry", id=key)
            rows.append((key, token, snapshot["raw_tags"][token]))
    return records.specification_digest(rows)


def _complete(search):
    return (search.get("complete") is True and not search.get("reason")
            and 0 < search["candidate_visits"] <= search["budget"])


def _place(work, spans, lanes):
    # Existing layout permissions, including movable leaders, are deliberately
    # absent from this transaction. Only copy new dimension bases back.
    proposed = deepcopy(work)
    keys = [span.key for span in spans]
    proposed["drafting"]["layout"] = {"dimensions": keys, "leaders": [], "max_lanes": lanes}
    candidate, report = draft_layout.plan(deepcopy(proposed), dxf.build(proposed), balance_chains=True)
    require(not report.get("withheld") and not report["unplaced"] and not report["font_findings"],
            "layout_infeasible", reasons=[item["reason"] for item in report["unplaced"][:8]],
            search=report.get("search", {}))
    search, balance = report["search"], report["balance"]
    require(_complete(search) and search["alternative_renders"] <= MAX_RENDERS
            and not balance.get("limited") and balance["option_probes"] <= balance["budget"]
            and ("search" not in balance or _complete(balance["search"])), "layout_incomplete")
    for i in range(-len(spans), 0):
        base = candidate["entities"][i]["base"]
        proposed["entities"][i]["base"] = base
        work["entities"][i]["base"] = deepcopy(base)
    require(records.specification_digest(proposed) == records.specification_digest(candidate),
            "layout_scope")
    return {"balance_chains": True, "targets": keys, "max_lanes": lanes,
            "search": search, "balance": balance, "changes": report["changes"]}


def _extensions(job, entity, span):
    """Both extension lines must leave their actual witnesses and reach the lane."""
    tol = units.model_tolerance(job)
    parts = draft_layout.dimension_graphics(entity)
    box = draft_layout.bounds(parts)
    require(box and draft_layout.inside(box, draft_layout.view_region(job), tol),
            "outside_view", id=span.key)
    strokes = draft_layout.dimension_strokes(entity, parts, tol)
    normal = span.axis.orthogonal()
    base = Vec2(entity.dxf.defpoint)
    gap = omnigb.style(job)["dimexo"] * units.viewport_scale(job)
    sides = []
    for point in (span.a, span.b):
        distance = (base - point).dot(normal)
        sign = math.copysign(1., distance)
        sides.append(sign)
        require(abs(distance) > gap + tol, "short_extension", id=span.key)
        segments = [sorted(((p - point).dot(normal) * sign, (q - point).dot(normal) * sign))
                    for p, q, witness in strokes if witness is not None and witness == point]
        require(any(abs(start - gap) <= tol and end >= abs(distance) - tol
                    for start, end in segments), "missing_extension", id=span.key)
    require(sides[0] == sides[1], "split_extensions", id=span.key)


def _rebind(job, row, span, seed, spec, indexed):
    # Read both ends again from the *saved feature entities*. A correct length
    # with shifted or reversed witnesses is not a successful binding.
    require(bind(job, row, indexed) == span, "changed_witness", id=span.key)
    entity = indexed[span.key]
    aligned = row["direction"] == "aligned"
    require(entity.dxftype() == "DIMENSION" and entity.dimtype == int(aligned)
            and entity.dxf.text in ("", "<>") and entity.dxf.layer == spec["layer"]
            and (aligned or entity.dxf.angle == spec["angle"]), "dimension_type", id=span.key)
    require(tuple(entity.dxf.defpoint2) == (*span.a, 0.)
            and tuple(entity.dxf.defpoint3) == (*span.b, 0.), "dimension_witness", id=span.key)
    cache = dimensions.cache_evidence(entity, units.model_tolerance(job))
    require(cache and cache["matches"], "dimension_cache", id=span.key)
    mm = units.MM[job["units"]]
    measured = cache["measured"] * mm
    printed = cache["cached_display"] * units.MM[job.get("display_units", job["units"])]
    half = row["resolution_mm"] / 2
    limit = min(half, job.get("tolerance_mm", .01))
    noise = 8 * max(math.ulp(v) for v in (measured, printed, span.length * mm))
    projection_noise = 8 * max(math.ulp(v * mm) for v in (*span.a, *span.b))
    require(noise < limit / 32 and abs(measured - span.length * mm) <= max(noise, projection_noise)
            and abs(measured - row["nominal_mm"]) <= limit + noise
            and abs(printed - row["nominal_mm"]) <= half + noise, "readback_value", id=span.key)
    _extensions(job, entity, span)
    return {"id": span.key, "intent": row["intent"], "direction": row["direction"],
            "native_dimtype": entity.dimtype,
            "witnesses": [row[k] | {"point": list(point), "handle": indexed[row[k]["entity"]].dxf.handle}
                          for k, point in (("from", span.a), ("to", span.b))],
            "nominal_mm": row["nominal_mm"], "resolution_mm": row["resolution_mm"],
            "limit_mm": limit, "measured_mm": measured, "printed_mm": printed,
            "initial_base": seed, "base": list(spec["base"]), "dimdec": spec["dimdec"]}


def _execute(job, requests, drawing, path, folder):
    req, layer, lanes = read_requests(job, requests, drawing)
    job, req = deepcopy(job), deepcopy(req)
    original = _roundtrip(job, folder / "source.dxf")
    if drawing is not None:
        actual = _read(drawing, req["input_sha256"])
        _check_rebuild(original, actual, "source")
        original = actual
    doc, snapshot = original
    before = _audit(doc, job, "source")
    indexed = dxf.indexed(doc.modelspace())
    digest = _original_digest(job, indexed, snapshot)
    spans = missing_spans(job, req["dimensions"], indexed)
    candidate = deepcopy(job)
    seeds = append_specs(candidate, req, layer, indexed, spans)
    layout = _place(candidate, spans, lanes)
    built = _roundtrip(candidate, folder / "candidate.dxf")
    saved, wire = built if path is None else _read(path)
    after_ids = dxf.indexed(saved.modelspace())
    require(list(after_ids) == [s["id"] for s in candidate["entities"]]
            and len(after_ids) == len(saved.modelspace()), "model_scope")
    require(_original_digest(job, after_ids, wire) == digest, "original_geometry")
    checks = [_rebind(candidate, row, span, seed, spec, after_ids)
              for row, span, seed, spec in zip(req["dimensions"], spans, seeds,
                                               candidate["entities"][-len(spans):])]
    if path is not None:
        _check_rebuild(built, (saved, wire), "candidate")
    after = _audit(saved, candidate, "candidate")
    evidence = {
        "schema": "saturncad.dimension_proposal.v1", "drawing_id": job["drawing_id"],
        "source": req["source"], "manifest_sha256": req["manifest_sha256"],
        "requests_sha256": records.specification_digest(req),
        "source_dxf_sha256": req.get("input_sha256"), "original_model_sha256": digest,
        "output_manifest_sha256": records.specification_digest(candidate),
        "model_units": job["units"], "display_units": job.get("display_units", job["units"]),
        "model_per_paper_mm": units.viewport_scale(job), "layer": layer,
        "dimexo_before_paper_mm": omnigb.style(job)["dimexo"],
        "dimexo_after_paper_mm": omnigb.style(candidate)["dimexo"],
        "source_checks": before, "layout": layout, "dimensions": checks, "output_checks": after,
        "readback": "rebuild" if path is None else "provided_dxf",
        "requires_review": True, "approval_verified": False, "release_ready": False,
        "native_association_verified": False,
    }
    if path is not None:
        require(records.digest(path) == wire["sha256"], "readback_changed")
        evidence["output_dxf_sha256"] = wire["sha256"]
    if drawing is not None:
        require(records.digest(drawing) == req["input_sha256"], "source_digest")
    return candidate, evidence


def _run(job, requests, drawing, path, scratch):
    try:
        with TemporaryDirectory(prefix="proposal-", dir=scratch) as folder:
            return _execute(job, requests, drawing, path, Path(folder))
    except ProposalError:
        raise
    except (ValueError, KeyError, IndexError, TypeError, ArithmeticError, OSError, DXFError,
            AttributeError, RecursionError) as exc:
        raise ProposalError("invalid_or_unreadable", cause=type(exc).__name__) from exc


def propose(job, requests, *, drawing=None, scratch=None):
    """Return a fresh v2 manifest and deterministic evidence, or raise ProposalError.

    Pass a request JSON path or decoded mapping. An external source DXF requires
    its exact input_sha256 in the request. No supplied file is written.
    """
    return _run(job, requests, drawing, None, scratch)


def verify_readback(job, requests, path, *, drawing=None, scratch=None):
    """Recompute from original inputs and independently verify a saved proposal."""
    require(path is not None, "missing_readback")
    return _run(job, requests, drawing, path, scratch)[1]
