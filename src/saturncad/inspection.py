"""Evidence from files actually on disk, before any operation that can repair them."""
from __future__ import annotations

from collections import Counter
import math
from pathlib import Path

import ezdxf

from . import dxf, records, units
from .datum import inspect_datums
from .semantics import infer_features
from .topology import inspect_topology


def _compact(geometry, meaning, chain):
    features={"skipped":"insufficient coverage"}
    if meaning:
        features={k:v for k,v in meaning["summary"].items() if k!="by_kind"}
        # Four equally spaced circular tables on an office plan are a lattice,
        # even when the same geometry would denote bores on a flange.
        names={"hole_array":"circle_array","hole_ring":"circle_ring","wall_pair":"parallel_pair",
               "axis_grid":"line_grid"}
        features["geometric_patterns"]=dict(Counter(names.get(f["kind"],f["kind"])
                                                   for f in meaning["features"]))
        features["functional_roles_verified"]=False
    return {
        "topology":{k:geometry[k] for k in ("status","complete","counts","by_code","coverage")},
        "features":features,
        "datums":chain["summary"] if chain else {"skipped":"insufficient coverage"},
        "impact":{k:len(v) if isinstance(v,list) else v for k,v in meaning["impact"].items()} if meaning else {}
    }


def inspect_drawing(source, *, tolerance_mm=None, job=None, mm_per_unit=None, boundary_layers=(),
                    changed_handles=(), requirements=None, max_entities=100_000, openings=False,
                    views=False, view_contract=None, ink=(), reflow=False):
    """Inspect a trusted DXF in bounded 2D scopes. No native or visual approval."""
    path=Path(source)
    if path.suffix.lower()!=".dxf":
        raise ValueError("Supply a DXF file or independent AutoCAD readback, never a renamed DWG")
    if reflow and not job:
        raise ValueError("Linear regeneration requires a reviewed job")
    if job:
        dxf.validate(job)
        if tolerance_mm is None:
            tolerance_mm=job.get("tolerance_mm",.01)
        elif tolerance_mm!=job.get("tolerance_mm",.01):
            raise ValueError("Inspection resolution must agree with the reviewed job")
    if tolerance_mm is None:
        raise ValueError("Specify --tolerance-mm or provide a reviewed job")
    before=records.digest(path)
    try:
        drawing=ezdxf.readfile(path)
    except ezdxf.DXFError as exc:
        raise ValueError("Unreadable DXF. Keep the original and inspect a copy in CAD.") from exc
    known={v:units.MM[k] for k,v in units.INSUNITS.items()}.get(int(drawing.units))
    from .topology import _units
    original_scale = _units(drawing,None,None)["mm_per_unit"]
    if mm_per_unit is not None and original_scale is not None and not math.isclose(
            original_scale,mm_per_unit,rel_tol=1e-12):
        raise ValueError("mm_per_unit conflicts with declared model units")
    space=drawing.modelspace()
    locations={changed_handles} if isinstance(changed_handles,str) else set(changed_handles)
    outside=[]
    if locations:
        present={e.dxf.handle:e.dxftype() for e in space}
        if any(not isinstance(h,str) or h.strip().upper() not in present for h in locations):
            raise ValueError("Use handles from this pre-change model space")
        locations={h.strip().upper() for h in locations}
        from .semantics import FEATURE_TYPES
        outside=sorted(h for h in locations if present[h] not in FEATURE_TYPES)
    geometry=inspect_topology(drawing,tolerance_mm=tolerance_mm,mm_per_unit=mm_per_unit,
                              boundary_layers=boundary_layers,max_entities=max_entities)
    mm=geometry["units"]["mm_per_unit"]
    meaning=chain=audit=walls=details=None
    lettering={}
    blockers=[]
    limitations=[]
    if outside:
        limitations.append("changed_entity_out_of_scope")
    if not len(space):
        blockers.append("empty_model")
    if geometry["by_severity"].get("error"):
        blockers.append("topology_error")
    if not geometry["complete"]:
        limitations.append("incomplete_topology")
    if view_contract is not None:
        fields={"expected_scales","require_locked","scale_labels","witnesses"}
        if (not isinstance(view_contract,dict) or not view_contract or set(view_contract)-fields
                or any(v is None for v in view_contract.values())):
            raise ValueError("Expected explicit view requirements without unit or budget overrides")
        views=True
    if views:
        from .detail_views import inspect_views
        details=inspect_views(drawing,mm_per_unit=mm_per_unit,tolerance_mm=tolerance_mm,
                              **(view_contract or {}))
        evidence=details["summary"]["by_severity"]
        if evidence.get("error"):
            blockers.append("detail_view_error")
        if evidence.get("coverage"):
            limitations.append("incomplete_views")
    if ink:
        from .ink_bounds import inspect_ink
        if isinstance(ink,str) or len(ink)>16 or len(set(ink))!=len(ink):
            raise ValueError("Select up to 16 distinct layouts for lettering inspection")
        for layout in ink:
            # Ink has physical area. Do not snap its contacts to model tolerance.
            evidence=lettering[layout]=inspect_ink(drawing,layout=layout)
            counts=evidence["counts"]
            if counts.get("overlap_witnesses"):
                blockers.append("glyph_contact:"+layout)
            if evidence["truncated"] or counts.get("unverified") or counts.get("uncertain_pairs"):
                limitations.append("incomplete_lettering:"+layout)
    if not mm or len(space)>max_entities:
        limitations.append("unknown_units" if not mm else "entity_budget")
    else:
        scale=mm_per_unit if known is not None else mm
        meaning=infer_features(drawing,tolerance_mm=tolerance_mm,curved_witnesses=True,
                               changed_handles=locations,mm_per_unit=scale)
        limits=meaning["summary"]["limits"]
        if "bulged_path_vertices_only" in limits:
            limitations.append("bulged_path_vertices_only")
        if set(limits)-{"bulged_path_vertices_only"}:
            limitations.append("feature_budget")
        # Ordinary TEXT carriers do not belong to geometric feature inference.
        # A rejected circle, line or dimension does: report a coverage gap
        # even if topology could inspect it on its own elevated XY plane.
        if meaning["summary"]["excluded_geometry"]:
            limitations.append("excluded_geometry")
        if openings:
            from .openings import infer_openings
            from .semantics import impact_for
            walls=infer_openings(drawing,tolerance_mm=tolerance_mm,mm_per_unit=scale)
            walls["impact"]=impact_for(walls,locations)
            if walls["summary"]["limits"]:
                limitations.append("openings_budget")
        chain=inspect_datums(drawing,tolerance_mm=tolerance_mm,
                             mm_per_unit=scale,requirements=requirements)
        if chain["summary"]["by_severity"].get("error"):
            blockers.append("datum_error")
        if chain["summary"]["by_severity"].get("coverage"):
            limitations.append("incomplete_dimensions")
        if job is not None:
            audit=dxf.audit(drawing,job)
            if not records.clean(audit):
                blockers.append("manifest_error")
        else:
            checks=drawing.audit()
            audit={"audit_errors":len(checks.errors),"audit_fixes":len(checks.fixes)}
            if any(audit.values()):
                blockers.append("dxf_integrity")
    redraw=None
    if reflow:
        from .reflow import compare_saved
        if len(space)>max_entities:
            limitations.append("regeneration_budget")
        else:
            redraw=compare_saved(path,job,before)
            if not redraw["counts"]["selected"]:
                limitations.append("no_linear_dimensions")
            elif not redraw["matches"]:
                blockers.append("dimension_regeneration")
    if records.digest(path)!=before:
        raise ValueError("Drawing changed during inspection")
    summary={
        "sha256":before,"model_entities":len(space),"tolerance_mm":tolerance_mm,
        "units":geometry["units"],"blockers":blockers,"limitations":limitations,
        "network_layers":geometry["scope"]["boundary_layers"],"across_all_layers_verified":False,
        "out_of_scope_changes":outside[:32],"out_of_scope_change_count":len(outside),
        "state":"failed" if blockers else "incomplete" if limitations else "review",
        "approval":False,"independent_native_execution":False,
        **_compact(geometry,meaning,chain),
    }
    if redraw is not None:
        summary["linear_regeneration"]=redraw["counts"]
    if walls:
        summary["opening_candidates"]=dict(Counter(f["kind"] for f in walls["features"]))
    if details:
        summary["views"]=details["summary"]
    if lettering:
        summary["lettering"]={k:v["counts"] for k,v in lettering.items()}
    if audit and job:
        summary["manifest"]={"clean":records.clean(audit),
                             "entity_errors":len(audit["entity_errors"]),
                             "drafting":dict(Counter(i["check"] for i in
                                                     audit.get("drafting",{}).get("findings",[])))}
    return {"schema":"saturncad.inspection.v1","summary":summary,
            **({"reflow":redraw} if reflow else {}),
            "job_sha256":records.specification_digest(job) if job else None,
            "requirements_sha256":records.specification_digest(requirements) if requirements is not None else None,
            "view_contract_sha256":records.specification_digest(view_contract) if view_contract else None,
            "detail_views":details,"lettering":lettering,
            "topology":geometry,"semantics":meaning,"openings":walls,"datums":chain,"audit":audit}
