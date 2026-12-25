"""Discipline-aware checks with separate automated, native and review evidence."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import ezdxf

from . import dxf, records
from .formal import drawing_text, internal_notes, pdf_metadata_notes
from .paper import check_pdf, preview, compare_reprints
from .pdfquality import strict_reader


from .profiles import DOMAINS, MODES


def choose_depth(mode, model_count, domain, job, contract, pdf, publication):
    if mode != "auto":
        return MODES[mode]
    if model_count >= 1000 or publication or (contract and pdf):
        return 2
    if pdf or contract or (job and job.get("sheet")) or domain in {"architecture", "civil", "workshop-layout"}:
        return 1
    return 0
OPAQUE = {"IMAGE", "PDFUNDERLAY", "ACAD_PROXY_ENTITY", "DWFUNDERLAY", "DGNUNDERLAY"}


def _row(name, level, state, evidence):
    return {"check": name, "evidence_level": level, "state": state, "evidence": evidence}


def _role_values(matches, spec):
    field=spec.get("field")
    expected=spec.get("values")
    if field is None and expected is None:
        return {}
    if field not in {"length","radius","measurement","text","closed","endpoints"} or not isinstance(expected,list):
        raise ValueError("Role values require a field and a list of reviewed expected values")
    supported={"length":{"LINE"},"radius":{"CIRCLE","ARC"},"measurement":{"DIMENSION"},
               "text":{"TEXT","MTEXT","ATTRIB"}, "closed":{"LWPOLYLINE","POLYLINE"},
               "endpoints":{"LINE"}}
    if spec["type"].upper() not in supported[field]:
        raise ValueError(f"{field} is unavailable on {spec['type']}")
    if field=="text":
        actual=sorted(drawing_text(e) for e in matches)
        expected=sorted(expected)
        return {"field":field,"expected_values":expected,"actual_values":actual,"values_ok":actual==expected}
    if field=="closed":
        if any(type(x) is not bool for x in expected):
            raise ValueError("Expected closure values must be boolean")
        actual=sorted(bool(e.closed if e.dxftype()=="LWPOLYLINE" else e.is_closed) for e in matches)
        return {"field":field,"expected_values":sorted(expected),"actual_values":actual,
                "values_ok":actual==sorted(expected)}
    from math import dist, isfinite

    tol=spec.get("tolerance",.01)
    if field=="endpoints":
        # Keep start/end order; allow only explicit 2D/3D coordinates.
        def pair(value):
            if (not isinstance(value,(list,tuple)) or len(value)!=2 or
                any(not isinstance(p,(list,tuple)) or len(p) not in (2,3) or
                    any(type(x) not in (int,float) or not isfinite(x) for x in p) for p in value)):
                raise ValueError("Endpoint values require two finite XY or XYZ points")
            return tuple(tuple(p)+(0,)*(3-len(p)) for p in value)
        if type(tol) not in (int,float) or not isfinite(tol) or tol<=0:
            raise ValueError("Endpoint tolerance must be positive and finite")
        actual=[(tuple(e.dxf.start),tuple(e.dxf.end)) for e in matches]
        wanted=[pair(v) for v in expected]
        # Bipartite matching avoids order-dependent pairing at nearby positions.
        candidates=[[j for j,(c,d) in enumerate(actual) if dist(a,c)<=tol and dist(b,d)<=tol]
                    for a,b in wanted]
        assigned={}
        def assign(i,seen):
            for j in candidates[i]:
                if j in seen:
                    continue
                seen.add(j)
                if j not in assigned or assign(assigned[j],seen):
                    assigned[j]=i
                    return True
            return False
        ok=len(actual)==len(wanted) and all(assign(i,set()) for i in range(len(wanted)))
        return {"field":field,"expected_values":wanted,"actual_values":actual,"values_ok":ok}
    if (type(tol) not in (int,float) or not isfinite(tol) or tol<=0 or
        any(type(value) not in (int,float) or not isfinite(value) for value in expected)):
        raise ValueError("Expected role measures and tolerance must be finite")
    if field=="length":
        actual=sorted(dist(e.dxf.start,e.dxf.end) for e in matches)
    elif field=="radius":
        actual=sorted(e.dxf.radius for e in matches)
    else:
        actual=sorted(e.get_measurement() for e in matches)
    expected=sorted(expected)
    ok=len(actual)==len(expected) and all(abs(x-y)<=tol for x,y in zip(actual,expected))
    return {"field":field,"expected_values":expected,"actual_values":actual,"values_ok":ok}


def _known_parts(doc, contract, domain):
    if not isinstance(contract, dict) or set(contract)-set(DOMAINS[domain]):
        raise ValueError("Contract must map known domain roles to checks")
    model = doc.modelspace()
    rows = []
    for role in DOMAINS[domain]:
        specs = contract.get(role, [])
        if not specs:
            rows.append(_row(role, "manual", "unverified", "No reviewed role expectations were supplied"))
            continue
        failures = []
        evidence = []
        for spec in specs:
            if not isinstance(spec.get("layer"), str) or not isinstance(spec.get("type"), str):
                raise ValueError("Each role expectation needs an explicit layer and entity type")
            count=spec["count"]
            if type(count) is not int or count<0:
                raise ValueError("Expected count must be a nonnegative integer")
            matches=[e for e in model if e.dxftype()==spec["type"].upper()
                     and e.dxf.layer.casefold()==spec["layer"].casefold()]
            result={"layer":spec["layer"],"type":spec["type"],"expected":count,"measured":len(matches)}
            result.update(_role_values(matches,spec))
            evidence.append(result)
            if count!=len(matches) or not result.get("values_ok",True):
                failures.append(result)
        rows.append(_row(role, "automated", "failed" if failures else "passed", evidence))
    return rows


def _dimension_duplicates(doc):
    duplicates=[]
    for layout in doc.layouts:
        seen={}
        for e in layout.query("DIMENSION"):
            key=tuple(tuple(v) for v in (e.dxf.defpoint, e.dxf.defpoint2, e.dxf.defpoint3)
                      if v is not None)
            if len(key)==3:
                key=(key[0],*sorted(key[1:]),e.dxf.dimtype % 32,e.dxf.angle)
                if key in seen:
                    duplicates.append([layout.name,seen[key],e.dxf.handle])
                seen[key]=e.dxf.handle
    return duplicates


def verify_print(first, second, dpi=100):
    """Compare physical extent, full-sheet pixels and visible crop per page."""
    return compare_reprints(first,second,dpi)["consistent"]


_CLASS = {"LINE":"AcDbLine","CIRCLE":"AcDbCircle","ARC":"AcDbArc","LWPOLYLINE":"AcDbPolyline",
          "TEXT":"AcDbText","MTEXT":"AcDbMText","HATCH":"AcDbHatch","TOLERANCE":"AcDbFcf",
          "MULTILEADER":"AcDbMLeader","LEADER":"AcDbLeader","ELLIPSE":"AcDbEllipse",
          "SPLINE":"AcDbSpline","INSERT":"AcDbBlockReference"}
_DIM_CLASS = {0:"AcDbRotatedDimension",1:"AcDbAlignedDimension",3:"AcDbDiametricDimension",
              4:"AcDbRadialDimension",5:"AcDb3PointAngularDimension"}


def _reported_edits(model, edits):
    """Check recorded sample coverage against the readback, not the report alone."""
    if not isinstance(edits,dict):
        return False
    expected=set()
    confirmed=set()
    for entity in model:
        kind=(_DIM_CLASS.get(entity.dimtype) if entity.dxftype()=="DIMENSION"
              else _CLASS.get(entity.dxftype()))
        if kind:
            expected.add(kind)
            if edits.get(kind)==entity.dxf.handle:
                confirmed.add(kind)
    return bool(expected) and expected==set(edits)==confirmed


def validate_publication(publication, drawing, pdf=None, *, require_native=False):
    """Bind paths and hashes. Legacy digest-only receipts make no CAD claims.

    Always require a plausible DWG for execution claims and at every QA gate.
    This is not proof that AutoCAD was the program writing a file.
    """
    autocad=publication["autocad"]
    paths={label:Path(autocad[key]) for label,key in (("dxf","readback"),("dwg","dwg"),("pdf","pdf"))
           if autocad.get(key)}
    if not {"dwg","dxf"} <= paths.keys() or paths["dxf"].resolve()!=drawing.resolve():
        raise ValueError("Publication does not identify this native DXF readback")
    if pdf is not None and ("pdf" not in paths or paths["pdf"].resolve()!=pdf.resolve()):
        raise ValueError("Publication does not identify this PDF")
    if {k: records.digest(p) for k,p in paths.items()}!=publication["trace"]["artifacts_sha256"]:
        raise ValueError("Publication artifact fingerprint changed")
    if not require_native and set(autocad)=={"readback","dwg"}:
        return autocad,paths
    # A matching digest can describe a log, a truncated DWG or an empty file.
    # Reject impossible headers. This check alone cannot authenticate execution.
    with paths["dwg"].open("rb") as stream:
        header=stream.read(6)
    if paths["dwg"].suffix.lower()!=".dwg" or not (header.startswith(b"AC10")
            and len(header)==6 and header[4:].isdigit() and paths["dwg"].stat().st_size>=256):
        raise ValueError("Native artifact lacks a valid DWG file header")
    return autocad, paths


def _pdf_checks(pdf, job, expected_text, full):
    from pypdf.errors import PdfReadError

    rows=[]
    try:
        reader=strict_reader(pdf.read_bytes())
        rows.append(_row("pdf_structure","automated","passed",{"pages":len(reader.pages)}))
        notes=pdf_metadata_notes(reader)
        rows.append(_row("pdf_user_metadata","automated","failed" if notes else "passed",notes))
    except (PdfReadError,ValueError) as e:
        return [_row("pdf_structure","automated","failed",str(e))]
    if job and "sheet" in job:
        paper=check_pdf(pdf,job)
        rows.append(_row("pdf_paper_and_crop","automated","passed" if paper["paper_and_crop_ok"] else "failed",paper))
    if expected_text:
        actual=" ".join(" ".join(p.extract_text() or "" for p in reader.pages).split())
        missing=[s for s in expected_text if " ".join(s.split()) not in actual]
        rows.append(_row("pdf_expected_text","automated","failed" if missing else "passed",{"missing":missing}))
    if full:
        import shutil
        from subprocess import SubprocessError

        if not shutil.which("pdftoppm"):
            rows.append(_row("pdf_render","automated","unverified","Poppler is unavailable"))
        else:
            try:
                with TemporaryDirectory(prefix=".render-check-",dir=pdf.parent) as out:
                    for page in range(1,len(reader.pages)+1):
                        preview(pdf,Path(out)/f"preview-{page}.png",page=page)
            except (OSError,SubprocessError) as exc:
                rows.append(_row("pdf_render","automated","failed",str(exc)))
            else:
                rows.append(_row("pdf_render","automated","passed",f"Poppler rendered {len(reader.pages)} pages"))
        rows.append(_row("pdf_visual_layout","manual","unverified","Inspect glyphs, hierarchy and collisions at output scale"))
    return rows


def inspect(drawing, mode="light", domain="general", job=None, contract=None, pdf=None,
            publication=None, expected_text=(), resource_metrics=None):
    t=perf_counter()
    if domain == "general" and job and "drafting" in job:
        domain = job["drafting"]["profile"]
    doc=ezdxf.readfile(drawing)
    model=doc.modelspace()
    # ezdxf audit can repair the in-memory document. Run it exactly once so
    # neither integrity nor manifest checks lose evidence of those repairs.
    result=dxf.audit(doc,job) if job else None
    if result is None:
        checks=doc.audit()
        errors,fixes=len(checks.errors),len(checks.fixes)
        type_counts=Counter(e.dxftype() for e in model)
        notes=internal_notes(doc)
    else:
        errors,fixes=result["audit_errors"],result["audit_fixes"]
        type_counts=result["entity_types"]
        notes=result["internal_notes"]
    rows=[_row("dxf_integrity","automated","failed" if errors or fixes else "passed",
               {"errors":errors,"fixes":fixes,"model_units":doc.units})]
    opaque=sorted(set(type_counts)&OPAQUE)
    rows.append(_row("model_entities","automated","failed" if not model or opaque else "passed",
                     {"types":dict(type_counts),"opaque_types":opaque}))
    rows.append(_row("formal_text","automated","failed" if notes else "passed",notes))
    depth=choose_depth(mode,len(model),domain,job,contract,pdf,publication)
    if result is not None:
        rows.append(_row("manifest_geometry","automated","passed" if records.clean(result) else "failed",result))
        if drafting := result.get("drafting"):
            for severity, state, level in (("A","failed","automated"),("B","warning","automated"),
                                           ("C","unverified","manual")):
                findings = [item for item in drafting["findings"] if item["severity"] == severity]
                rows.append(_row("drafting:"+severity,level,state if findings else "passed",
                                 {"profile":drafting["profile"],"sources":drafting["sources"],"findings":findings}))
        scope=records.trace(job,result,{"dxf":records.digest(drawing)})
        rows.extend(_row("requirement:"+r["id"],"manual","unverified",r["statement"])
                    for r in scope["requirements"] if r["scope"] in {"required","undecided"} and
                    r["state"] in {"undecided","review_needed"})
    if depth or contract:
        rows.extend(_known_parts(doc,contract or {},domain))
    if depth:
        symbols=[]
        for layout in doc.layouts:
            for e in layout:
                if e.dxftype() in {"TEXT","MTEXT","ATTRIB"}:
                    content=drawing_text(e)
                    if not content.strip() or "\ufffd" in content or e.dxf.style not in doc.styles:
                        symbols.append([layout.name,e.dxf.handle])
        rows.append(_row("text_encoding_and_styles","automated","failed" if symbols else "passed",symbols))
        repeats=_dimension_duplicates(doc)
        rows.append(_row("duplicate_dimensions","automated","failed" if repeats else "passed",repeats))
    if publication:
        native,paths=validate_publication(publication,drawing,pdf,require_native=True)
        pdf=paths.get("pdf")
        count=native.get("model_entities")
        consistent=(native.get("editable_reopened") is True and type(count) is int and count==len(model)>0)
        rows.append(_row("dwg_reopen","AutoCAD","passed" if consistent else "failed",
                         {"sha256":records.digest(paths["dwg"]),"model_entities":count,
                          "readback_entities":len(model),"basis":"supplied native record, not independent attestation"}))
        edits=native.get("edit_samples",{})
        state=("passed" if consistent and _reported_edits(model,edits) else "failed") if edits else "unverified"
        rows.append(_row("dwg_edit_samples","AutoCAD",state,edits or "No actual edit-and-restore samples"))
        ref=native.get("replot")
        if depth==2 and pdf and ref:
            reference=Path(ref)
            if reference.samefile(pdf):
                raise ValueError("Independent plot must be a separate artifact")
            if records.digest(reference)!=native["replot_sha256"]:
                raise ValueError("Independent plot fingerprint changed")
            review=compare_reprints(pdf,reference)
            rows.append(_row("dwg_pdf_consistency","AutoCAD","passed" if review["consistent"] else "failed",
                             {"basis":"reported reprint of reopened DWG",**review}))
    if pdf:
        rows.extend(_pdf_checks(pdf,job,expected_text,depth==2))
    if depth==2:
        completed={r["check"] for r in rows}
        for name in ("dwg_reopen","dwg_edit_samples","dwg_pdf_consistency"):
            if name not in completed:
                rows.append(_row(name,"AutoCAD","unverified","Matching native evidence was not supplied"))
        if not pdf and job and "pdf" in job.get("required_formats",[]):
            rows.append(_row("pdf_structure","automated","unverified","Requested PDF was not supplied"))
    states=Counter(r["state"] for r in rows)
    return {"mode":mode,"execution_depth":("lite","standard","advanced")[depth],
            "domain":domain,"rows":rows,"coverage":dict(states),
            "verified_fraction":{"passed":states["passed"],"checks":len(rows)},
            "timing_seconds":round(perf_counter()-t,4),"model_calls":0,
            "tokens":None,"supplied_resource_metrics":resource_metrics}
