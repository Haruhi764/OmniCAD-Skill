"""Strict typed acceptance gates layered above the backward-compatible OQA report."""
import math
import re

import ezdxf

from . import dimensions, oqa, records

CRITICAL_FIELDS = {
    "architecture": {"walls": {"endpoints","closed"}, "axes": {"endpoints","length"}, "dimensions": {"measurement"}},
    "civil": {"geometry": {"endpoints","closed","length","radius"}, "axes": {"endpoints","length"},
              "elevations": {"text"}},
    "mechanical": {"profile": {"length","radius","endpoints","closed"}, "dimensions": {"measurement"}},
    "food-process": {"flow": {"endpoints"}, "sequence": {"text"}, "labels": {"text"}},
    "workshop-layout": {"walls": {"endpoints","closed"}, "axes": {"endpoints","length"},
                        "dimensions": {"measurement"}, "routes": {"endpoints"}, "schedule": {"text"}},
}
NUMERIC = {"endpoints","length","radius","measurement"}


def _check_dimensions(doc, tolerance):
    bad, manual, unchecked_cache = [], [], []
    for layout in doc.layouts:
        for entity in layout.query("DIMENSION"):
            raw = entity.dxf.text
            if raw in ("", "<>"):
                if entity.dimtype in (0, 1):
                    cache = dimensions.cache_evidence(entity, tolerance or 0., modelspace=layout.is_modelspace)
                    if cache is None:
                        unchecked_cache.append(entity.dxf.handle)
                    elif not cache["matches"]:
                        bad.append({"handle": entity.dxf.handle, **cache})
                continue
            override = raw.strip()
            if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", override):
                measurement=entity.get_measurement()
                if tolerance is None or not isinstance(measurement,(float,int)):
                    manual.append(entity.dxf.handle)
                else:
                    factor=1. if entity.dimtype in (2,5) else entity.override().get("dimlfac",1)
                    if factor < 0:
                        factor=1. if layout.is_modelspace else -factor
                    display=measurement*factor
                    if abs(float(override)-display)>tolerance*abs(factor):
                        bad.append({"handle":entity.dxf.handle,"override":override,"measured":measurement,
                                    "display_expected":display})
            else:
                manual.append(entity.dxf.handle)
    return oqa._row("dimension_display", "automated+manual",
                    "failed" if bad else "unverified" if manual or unchecked_cache else "passed",
                    {"conflicts": bad, "manual_overrides": manual, "unverified_cache": unchecked_cache})


def evaluate(drawing, domain, contract, job=None, pdf=None, publication=None,
             review=None, target="dwg-pdf"):
    if domain not in CRITICAL_FIELDS or target not in {"dxf","dwg-pdf"}:
        raise ValueError("Select a typed profile and target")
    if not isinstance(contract,dict) or not isinstance(contract.get("roles"),dict):
        raise ValueError("Acceptance contract requires a roles object")
    if job and "drafting" in job and job["drafting"]["profile"] != domain:
        raise ValueError("The acceptance domain must match the manifest drafting profile")
    units=contract.get("model_units")
    if type(units) is not int or units<=0:
        raise ValueError("Specify expected DXF INSUNITS code")
    roles=contract["roles"]
    for specs in roles.values():
        for spec in specs:
            if spec.get("field") in NUMERIC:
                tolerance=spec.get("tolerance")
                if type(tolerance) not in (int,float) or not math.isfinite(tolerance) or tolerance<=0:
                    raise ValueError("Each numeric expectation needs its own explicit digital tolerance")
    tolerance=contract.get("dimension_display_tolerance")
    if tolerance is not None and (type(tolerance) not in (int,float) or not math.isfinite(tolerance) or tolerance<=0):
        raise ValueError("Invalid dimension display verification tolerance")
    files = {"dxf": drawing}
    if pdf:
        files["pdf"] = pdf
    if publication:
        _, paths = oqa.validate_publication(publication, drawing, pdf)
        files.update(paths)
    hashes = {key: records.digest(value) for key, value in files.items()}
    base=oqa.inspect(drawing,"full" if target=="dwg-pdf" else "standard",domain,job,roles,pdf,publication)
    rows=base["rows"]
    doc=ezdxf.readfile(drawing)
    rows.append(oqa._row("expected_units","automated","passed" if doc.units==units else "failed",
                         {"expected":units,"actual":doc.units}))
    rows.append(_check_dimensions(doc,tolerance))
    # Counts by themselves are not geometry verification.
    missing=[]
    for role,fields in CRITICAL_FIELDS[domain].items():
        if not any(s.get("field") in fields and s.get("values") and s.get("count",0)>0
                   for s in roles.get(role, [])):
            missing.append(role)
    rows.append(oqa._row("critical_expectations","automated","unverified" if missing else "passed",
                         {"missing_role_values":missing}))
    if job is None:
        rows.append(oqa._row("reviewed_manifest","manual","unverified",
                             "Role samples do not prove full drawing completeness; supply reviewed manifest"))
    elif target=="dwg-pdf" and not job.get("sheet"):
        rows.append(oqa._row("sheet_expectations","manual","unverified","No reviewed sheet and scale"))
    if hashes != {key: records.digest(value) for key, value in files.items()}:
        raise ValueError("Drawing or publication changed during acceptance")
    intent_sha256=records.specification_digest({"job":job,"contract":contract,"domain":domain,"target":target})
    for name in ("engineering_completeness","visual_labels","layout_and_scale"):
        rows.append(oqa._row(name,"manual","unverified","Independent release authority required"))
    # Soft checks never compensate for a failing hard gate.
    soft={"visual_labels","layout_and_scale","pdf_visual_layout","duplicate_dimensions","drafting:B"}
    hard=[r for r in rows if r["check"] not in soft]
    failures=[r["check"] for r in hard if r["state"]=="failed"]
    pending=[r["check"] for r in hard if r["state"]!="passed" and r["state"]!="failed"]
    if target=="dwg-pdf":
        for name in ("dwg_reopen","dwg_edit_samples","dwg_pdf_consistency","pdf_structure","pdf_paper_and_crop","pdf_render"):
            if not any(r["check"]==name and r["state"]=="passed" for r in rows) and name not in failures:
                pending.append(name)
    quality=[r for r in rows if r["check"] in soft]
    points=sum(r["state"]=="passed" for r in quality)
    verdict="failed" if failures or any(r["state"]=="failed" for r in quality) else (
        "pending" if pending or any(r["state"]!="passed" for r in quality) else "passed")
    evidence_summary = {
        "automated": [r["check"] for r in rows if r["evidence_level"] == "automated" and r["state"] == "passed"],
        "independent_program": {"state": "unverified", "evidence": "Attach a separate reference comparison"},
        "native_report": [r["check"] for r in rows if r["evidence_level"] == "AutoCAD" and r["state"] == "passed"],
        "human_visual": "pending_authority",
        "professional_signoff": "pending_authority",
    }
    return {"domain":domain,"target":target,"verdict":verdict,"hard_failures":sorted(set(failures)),
            "hard_pending":sorted(set(pending)), "soft_score":{"earned":points,"available":len(quality),
            "unverified":sum(r["state"]=="unverified" for r in quality)},
            "sha256":hashes,"intent_sha256":intent_sha256,"rows":rows,"evidence_summary":evidence_summary,
            "authorization":{"state":"pending","legacy_review_ignored":review is not None},
            "tolerance_scope":"digital comparison only, not manufacturing/installation tolerance"}
