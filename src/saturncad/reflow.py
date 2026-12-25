"""Reproduce a persisted linear-dimension cache in an expendable document.

This is a renderer differential, not an AutoCAD edit, release approval or
generic DWG equivalence test. Compare only SaturnCAD linear and aligned objects.
"""
from collections import Counter
import math
from pathlib import Path

import ezdxf

from . import dimensions, dxf, records, units


def _point(value):
    return tuple(float(component) for component in value)


def _orientation(angle):
    a=math.radians(angle)
    return math.cos(a),math.sin(a)


def _display(d):
    block=d.get_geometry_block()
    if block is None:
        raise ValueError("Missing anonymous dimension block")
    lines, arrows, labels, other = [], [], [], []
    for child in block:
        kind=child.dxftype()
        v=child.dxf
        if kind=="POINT":
            continue
        common=(v.layer.casefold(),v.color,v.invisible,v.lineweight,
                v.linetype.upper(),v.get("true_color"),v.get("transparency"))
        if kind=="LINE":
            lines.append((common,_point(v.start),_point(v.end)))
        elif kind=="INSERT":
            arrows.append((common,v.name.casefold(),_point(v.insert),
                           v.xscale,v.yscale,v.zscale,_orientation(v.rotation),_point(v.extrusion)))
        elif kind=="MTEXT":
            labels.append((child.plain_text(),common,_point(v.insert),v.char_height,
                           v.style.casefold(),v.attachment_point,_orientation(child.get_rotation()),
                           child.text,_point(v.extrusion),v.get("width",0.),v.get("bg_fill",0)))
        else:
            other.append(kind)
    return {"witness":(_point(d.dxf.defpoint2),_point(d.dxf.defpoint3)),
            "geometry":(_point(d.dxf.defpoint),d.get_measurement(),d.dxf.text),
            "anchor":_point(d.dxf.text_midpoint),
            "strokes":lines,"arrows":arrows,"labels":labels,"extra":other}


def _matches(a,b,eps):
    if isinstance(a,(tuple,list)):
        return (isinstance(b,(tuple,list)) and len(a)==len(b) and
                all(_matches(x,y,eps) for x,y in zip(a,b)))
    if type(a) is float and type(b) in (int,float):
        return math.isfinite(a) and math.isfinite(b) and abs(a-b)<=eps
    return a==b


def compare_saved(path,job,sha,*,limit=4096):
    """Reread and reflow on a private in-memory copy only. Never write it."""
    path=Path(path)
    if records.digest(path)!=sha:
        raise ValueError("Drawing changed before regeneration check")
    selected=[s for s in job["entities"] if s["type"] in ("linear_dimension","aligned_dimension")]
    if len(selected)>limit:
        raise ValueError("Linear regeneration budget exceeded")
    doc=ezdxf.readfile(path)
    lookup=dxf.indexed(doc.modelspace())
    tolerance=units.model_tolerance(job)
    # Reinforce a job tolerance with a strict digital motion check in mm.
    eps=min(tolerance,1e-6/units.MM[job["units"]],1e-9)
    items=[]
    for spec in selected:
        item={"id":spec["id"],"differences":[]}
        items.append(item)
        d=lookup.get(spec["id"])
        if d is None or d.dxftype()!="DIMENSION" or d.dimtype not in (0,1):
            item["differences"].append("missing_or_wrong_type")
            continue
        item.update(handle=d.dxf.handle,measurement=d.get_measurement())
        if d.dxf.text not in ("","<>") or not d.get_geometry_block():
            item["differences"].append("missing_block_or_literal_override")
            continue
        first=_display(d)
        before=dimensions.cache_evidence(d,tolerance)
        if not before or not before["matches"]:
            item["differences"].append("invalid_saved_measurement")
        dimensions.render_cache(d.override())
        last=_display(d)
        after=dimensions.cache_evidence(d,tolerance)
        if not after or not after["matches"]:
            item["differences"].append("invalid_redrawn_measurement")
        for k in first:
            if not _matches(first[k],last[k],eps):
                item["differences"].append(k)
        for stage,view in (("before",first),("after",last)):
            item[stage+"_text"]=view["labels"][0][0] if len(view["labels"])==1 else None
            item[stage+"_anchor"]=view["anchor"]
            item[stage+"_lines"]=len(view["strokes"])
        if first["extra"]:
            item["differences"].append("unsupported_display_primitive")
    if records.digest(path)!=sha:
        raise ValueError("Drawing changed during regeneration check")
    issues=Counter(k for item in items for k in item["differences"])
    return {"schema":"saturncad.linear-reflow.v1","sha256":sha,"items":items,
            "counts":{"selected":len(selected),"compared":sum("after_text" in v for v in items),
                      "differing":sum(bool(v["differences"]) for v in items),"by_field":dict(issues)},
            "matches":bool(items) and not issues,"native_verified":False,"release_authorized":False}


def preflight(path, job, sha):
    """Regeneration is only defined for authored linear/oblique axes."""
    if any(s["type"] in ("linear_dimension","aligned_dimension") for s in job["entities"]):
        return compare_saved(path,job,sha)
    return None
