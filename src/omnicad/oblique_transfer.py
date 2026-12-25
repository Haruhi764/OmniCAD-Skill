"""Bounded DXF → AutoCAD DWG handoff for explicitly requested oblique dimensions.

A portable DXF must not be treated as a persistent oblique master. The scripts
are separate, opt-in, for a trusted, isolated Core Console working directory.
No CAD host is launched. Verification measures the saved graphics on both
sides of a DWG reopen and an *unsaved* forced regeneration.
"""
from __future__ import annotations

import math
from pathlib import Path
import re

import ezdxf
from ezdxf.math import Vec2

from . import dimensions, native_oblique, records
from .manifest import number


def _style(entity):
    style = entity.override()
    # override.get() can omit a schema default that is absent from the DXF.
    values = {key: style.get(key, getattr(style.dimstyle.dxf, key)) for key in (
        "dimlfac", "dimdec", "dimlunit", "dimexe", "dimexo", "dimscale", "dimtxt",
        "dimse1", "dimse2", "dimfxlon", "dimrnd", "dimalt", "dimtol", "dimlim")}
    return values


def _samples(source, contract):
    if (not isinstance(contract,dict) or set(contract) !=
            {"source_sha256","insunits","tolerance","probe_height","dimensions"}):
        raise ValueError("Require source_sha256, insunits, tolerance, probe_height and dimensions")
    if source.suffix.lower() != ".dxf" or records.digest(source) != contract["source_sha256"]:
        raise ValueError("Use the exact reviewed DXF")
    doc=ezdxf.readfile(source)
    if type(contract["insunits"]) is not int or doc.units!=contract["insunits"] or not doc.units:
        raise ValueError("Missing or mismatched drawing units")
    tolerance=number(contract["tolerance"],"space-unit tolerance",0)
    probe=number(contract["probe_height"],"unsaved trial text height",0)
    if not 1e-8<=probe<=1e7 or not 1e-12<=tolerance<probe/4:
        raise ValueError("Invalid probe height or verification resolution")
    items=contract["dimensions"]
    if not isinstance(items,list) or not 1<=len(items)<=256:
        raise ValueError("Use 1 to 256 reviewed dimensions in the active space")
    space=doc.modelspace() if doc.header["$TILEMODE"] else doc.layouts.active_layout()
    samples={}
    for item in items:
        if not isinstance(item,dict) or set(item)!={"handle","direction_deg","max_extension","expected"}:
            raise ValueError("Use handle, direction_deg, max_extension and expected for every dimension")
        h=item["handle"]
        if not isinstance(h,str) or not re.fullmatch("[1-9A-F][0-9A-F]{0,15}",h) or h in samples:
            raise ValueError("Invalid or duplicate dimension handle")
        e=doc.entitydb.get(h)
        if (not e or e.dxftype()!="DIMENSION" or e.dimtype not in (0,1)
                or e.get_layout()!=space or e.dxf.text not in ("","<>")
                or e.dxf.extrusion!=(0,0,1) or e.dxf.defpoint.z!=0
                or e.dxf.invisible or e.dxf.defpoint2.z!=0 or e.dxf.defpoint3.z!=0
                or doc.layers.get(e.dxf.layer).is_locked()
                or doc.layers.get(e.dxf.layer).is_off() or doc.layers.get(e.dxf.layer).is_frozen()
                or not doc.layers.get(e.dxf.layer).dxf.plot):
            raise ValueError(f"{h}: require an editable XY measurement in the active space")
        start,end=e.dxf.defpoint2,e.dxf.defpoint3
        expected=number(item["expected"],"expected measured length",0)
        if (not math.isfinite(e.get_measurement()) or abs(e.get_measurement()-expected)>tolerance
                or expected<=tolerance or not (dimensions.cache_evidence(e,0,modelspace=space.is_modelspace)
                                               or {}).get("matches")):
            raise ValueError(f"{h}: verify the source measurement and numerical display")
        axis=e.dxf.angle if e.dimtype==0 else (end-start).angle_deg
        style=_style(e)
        height=style["dimtxt"]
        if (any(style[k] for k in ("dimalt","dimtol","dimlim","dimrnd","dimfxlon"))
                or not all(math.isfinite(v) for v in style.values())
                or style["dimscale"]<=0 or min(style["dimexe"],style["dimexo"])<0):
            raise ValueError("Require plain linear dimensions with explicit, positive drawing scale")
        if (not math.isfinite(height) or height<=0 or abs(probe-height)<=tolerance
                or style.get("dimse1",0) or style.get("dimse2",0)):
            raise ValueError("Two visible extensions and a distinct test height are required")
        budget=number(item["max_extension"],"max_extension",0)
        route=native_oblique.plan(h,start,end,e.dxf.defpoint,axis,
                    number(item["direction_deg"],"WCS angle"),max_extension=budget,
                    beyond_dimension_line=style["dimexe"]*style["dimscale"])
        samples[h]=(e,axis,route,budget)
    if records.digest(source)!=contract["source_sha256"]:
        raise ValueError("DXF changed during preflight")
    return doc,samples


def _guarded(name,outputs,handles,commands):
    # Only emit constants, validated handles and formatted positive numbers.
    # Check active space, UCS, units and destination before the first write.
    insunits=next(iter(handles.values()))[0].doc.units
    setup=['(setq oc-prefix (getvar "DWGPREFIX"))',
           '(setq oc-ok (and (= (strcase (getvar "DWGNAME")) "'+name+'") '
           f'(= (getvar "INSUNITS") {insunits}) '
           '(equal (getvar "UCSXDIR") (list 1.0 0.0 0.0) 1e-10) '
           '(equal (getvar "UCSYDIR") (list 0.0 1.0 0.0) 1e-10) '
           '(equal (getvar "ANGBASE") 0.0 1e-10) (= 0 (getvar "ANGDIR")) (= 0 (getvar "AUNITS")) '
           '(or (= 1 (getvar "TILEMODE")) (= 1 (getvar "CVPORT")))))']
    for target in outputs:
        setup.append(f'(if (findfile (strcat oc-prefix "{target}")) (setq oc-ok nil))')
    for h in handles:
        setup.append(f'(if (not (and (setq oc-e (handent "{h}")) '
                     '(= (cdr (assoc 0 (entget oc-e))) "DIMENSION") '
                     '(= (cdr (assoc 410 (entget oc-e))) (getvar "CTAB")))) (setq oc-ok nil))')
    lines=setup+['(if (not oc-ok) (princ "HANDOFF-BLOCKED"))',
                 '(setq oc-fd (getvar "FILEDIA"))','(if oc-ok (setvar "FILEDIA" 0))']
    lines += [f'(if oc-ok {command})' for command in commands]
    lines += ['(setvar "FILEDIA" oc-fd)']
    return "\n".join(lines)+"\n"


def scripts(samples,probe):
    first=[v[2]["script_form"] for v in samples.values()]
    first+=['(command "_.REGEN")','(command "_.DXFOUT" (strcat oc-prefix "before.dxf") "")',
            '(command "_.QSAVE" "" (strcat oc-prefix "candidate.dwg"))']
    second=['(command "_.REGEN")','(command "_.DXFOUT" (strcat oc-prefix "opened.dxf") "")']
    for h in samples:
        second.append(f'(command "_.DIMOVERRIDE" "DIMTXT" {probe:.15f} "" (handent "{h}") "")')
    second+=['(command "_.REGEN")','(command "_.DXFOUT" (strcat oc-prefix "proof.dxf") "")']
    return {"apply.scr":_guarded("INPUT.DXF",["before.dxf","candidate.dwg"],samples,first),
            "reopen.scr":_guarded("CANDIDATE.DWG",["opened.dxf","proof.dxf"],samples,second)}


def stage(source,contract,folder):
    source,folder=Path(source),Path(folder)
    _,samples=_samples(source,contract)
    commands=scripts(samples,contract["probe_height"])
    folder.mkdir(exist_ok=False)
    records.copy_new(source,folder/"input.dxf")
    if records.digest(folder/"input.dxf")!=contract["source_sha256"]:
        raise ValueError("Source changed while staging")
    for name,body in commands.items():
        with (folder/name).open("x",encoding="ascii") as script:
            script.write(body)
    return {"state":"staged_only","count":len(samples),"source_sha256":contract["source_sha256"],
            "scripts":{n:records.digest(folder/n) for n in commands},
            "cad_executed":False,"requires":"Isolated AutoCAD DWG save, reopen and unsaved regeneration"}


def _directions(entity,angle,budget,tolerance):
    observed=native_oblique.extension_angles(entity,tolerance)
    valid=all(len(values)==1 and abs((values[0]-angle+90)%180-90)<=1e-6 for values in observed)
    if valid:
        # Do not accept a correct angle on a tiny, detached or unbounded stroke.
        axis=Vec2.from_deg_angle(entity.dxf.angle) if entity.dimtype==0 else (
            Vec2(entity.dxf.defpoint3)-Vec2(entity.dxf.defpoint2)).normalize()
        normal=axis.orthogonal()
        style=_style(entity)
        gap=style["dimexo"]*style["dimscale"]
        over=style["dimexe"]*style["dimscale"]
        for witness in (entity.dxf.defpoint2,entity.dxf.defpoint3):
            for line in entity.get_geometry_block().query("LINE"):
                a,b=line.dxf.start,line.dxf.end
                if (b-a).magnitude<=tolerance or (witness-a).cross((b-a).normalize()).magnitude>tolerance:
                    continue
                depth=Vec2(entity.dxf.defpoint-witness).dot(normal)
                offsets=sorted(math.copysign(1,depth)*Vec2(p-witness).dot(normal) for p in (a,b))
                if (not all(math.isfinite(x) for x in (*offsets,depth,gap,over))
                        or abs(offsets[0]-gap)>tolerance or abs(offsets[1]-abs(depth)-over)>tolerance
                        or offsets[0]>=abs(depth) or
                        max(p.distance(witness) for p in (a,b))>budget+tolerance):
                    valid=False
    return observed,valid


def verify(source,contract,folder):
    folder=Path(folder)
    original,samples=_samples(Path(source),contract)
    tol=contract["tolerance"]
    probe=contract["probe_height"]
    scripts_=scripts(samples,probe)
    files=["input.dxf","candidate.dwg","before.dxf","opened.dxf","proof.dxf",*scripts_]
    hashes={f:records.digest(folder/f) for f in files}
    if hashes["input.dxf"]!=contract["source_sha256"] or any(
            (folder/f).read_text(encoding="ascii")!=body for f,body in scripts_.items()):
        raise ValueError("Staged inputs differ from the reviewed job")
    with (folder/"candidate.dwg").open("rb") as f:
        if not re.fullmatch(rb"AC10\d\d",f.read(6)):
            raise ValueError("Missing DWG header")
    findings=[]
    checks={}
    def inventory(doc):
        return {(e.dxf.handle,layout.name,e.dxftype(),e.dxf.layer) for layout in doc.layouts for e in layout
                if e.dxftype()!="VIEWPORT"}
    reference=inventory(original)
    for fn in ("before.dxf","opened.dxf","proof.dxf"):
        result=ezdxf.readfile(folder/fn)
        checks[fn]={}
        if result.units!=original.units or inventory(result)!=reference:
            findings.append([fn,"units or entity inventory"])
        for h,(old,axis,route,budget) in samples.items():
            e=result.entitydb.get(h)
            if not e or e.dxftype()!="DIMENSION" or e.dimtype!=old.dimtype:
                findings.append([fn,h,"missing or wrong type"])
                continue
            angles,clear=_directions(e,route["direction_deg"],budget,tol)
            current, prior = _style(e), _style(old)
            height=current.pop("dimtxt")
            original_height=prior.pop("dimtxt")
            wanted=probe if fn=="proof.dxf" else original_height
            style_same=all(math.isclose(v,prior[k],rel_tol=1e-12,abs_tol=1e-12) for k,v in current.items())
            cache=dimensions.cache_evidence(e,0.,modelspace=old.get_layout().is_modelspace)
            measured=e.get_measurement()
            checks[fn][h]=dict(angles_deg=angles,measurement=measured,cache=cache,text_height=height)
            if (not style_same or not clear or not cache or not cache["matches"] or e.dxf.text not in ("","<>")
                    or not math.isfinite(measured) or not math.isclose(height,wanted,rel_tol=1e-9,abs_tol=1e-12)
                    or abs(measured-old.get_measurement())>tol
                    or any(e.dxf.get(k).distance(old.dxf.get(k))>tol for k in ("defpoint2","defpoint3"))
                    or abs(Vec2(e.dxf.defpoint-old.dxf.defpoint).dot(Vec2.from_deg_angle(axis).orthogonal()))>tol
                    or (e.dimtype==0 and abs((e.dxf.angle-axis+180)%360-180)>1e-7)):
                findings.append([fn,h,"direction, witness, offset, budget, display or regeneration mismatch"])
    if hashes!={f:records.digest(folder/f) for f in files}:
        raise ValueError("Handoff artifacts changed during verification")
    return {"state":"failed" if findings else "readbacks_consistent","findings":findings,
            "checks":checks,"sha256":hashes,"native_provenance":"external_execution_record_required",
            "full_drawing_approval":False,"standalone_oblique_dxf":False}
