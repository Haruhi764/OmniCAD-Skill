"""Artifact fingerprints, requirement evidence, change history and recovery."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil

from .manifest import nonempty, point, validate


def digest(path):
    h=sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda:source.read(1<<20),b""):
            h.update(block)
    return h.hexdigest()


def write_json(path, payload):
    with Path(path).open("x",encoding="utf-8",newline="\n") as out:
        json.dump(payload,out,ensure_ascii=False,indent=2)
        out.write("\n")


def drawing_checkpoint(job, path):
    """Fingerprint the loaded manifest, builder and libraries used by its proof."""
    import ezdxf
    root=Path(__file__).parent
    sources=("dxf.py","manifest.py","annotations.py","dimensions.py","omnigb.py","formal.py",
             "dxf_io.py","primitives.py","units.py","records.py","draft_audit.py","draft_layout.py","omni_gb_standards.json")
    spec=json.dumps(job,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
    return {"manifest_sha256":sha256(spec).hexdigest(), "drawing":str(path.resolve()),
            "ezdxf_version":ezdxf.__version__, "builder":{name:digest(root/name) for name in sources}}


def clean(audit):
    flags=("entity_errors","unexpected_ids","untagged_model_entities","layers_bad","sheet_errors",
           "duplicates","possible_text_overlaps","audit_errors","audit_fixes")
    return (audit.get("units_match", audit["units_mm"]) and audit.get("measurement_match", True)
            and not any(audit[k] for k in flags) and not audit.get("internal_notes")
            and not any(item["severity"] == "A" for item in audit.get("drafting", {}).get("findings", [])))


def specification_digest(spec):
    payload = json.dumps(spec,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)
    return sha256(payload.encode("ascii")).hexdigest()


def trace(job,audit,artifacts,reviews=None):
    rows=[]
    for req in job["requirements"]:
        key=req["id"]
        ids=req.get("entities",[])
        scope=req["scope"]
        bad=[i for i in ids if i in audit["entity_errors"]]
        intent_sha256=specification_digest(req)
        if scope in {"excluded","undecided"}:
            state=scope
        elif bad:
            state="failed"
        elif req.get("visual",False) or not ids:
            state="review_needed"
        else:
            state="verified"
        rows.append({"id":key,"statement":req["statement"],"source":req["source"],"scope":scope,
                     "decision":req.get("decision"),"state":state,"entities":ids,"issues":bad,
                     "visual_evidence":None,"intent_sha256":intent_sha256,"reviewer":None})
    blocking=[r["id"] for r in rows if r["scope"] in {"required","undecided"} and r["state"]!="verified"]
    missing=sorted(set(job.get("required_formats",["dxf"]))-artifacts.keys())
    valid=clean(audit) and not blocking and not missing
    return {"drawing_id":job["drawing_id"],"artifacts_sha256":artifacts,"requirements":rows,
            "blocking_requirements":blocking,"missing_formats":missing,"checks_clear":clean(audit),
            "candidate_ready":valid,"release_ready_by_manifest":False,
            "authorization":{"state":"pending","legacy_review_ignored":reviews is not None}}


def revise(job,doc,drawing,changes,outdir):
    import ezdxf
    from .dxf import audit, indexed, save_new
    from .intent import snapshot
    from .omnigb import DIMENSIONS
    from ezdxf.math import Matrix44

    if digest(drawing)!=changes["input_sha256"]:
        raise ValueError("Revision has a stale baseline fingerprint")
    indexed_entities=indexed(doc.modelspace())
    expected=deepcopy(job)
    specs={e["id"]:e for e in expected["entities"]}
    if not changes["operations"]:
        raise ValueError("Revision has no operations")
    before=snapshot(doc)
    chosen=set()
    if not clean(audit(doc,job)):
        raise ValueError("Baseline failed preflight; revisions require a matching OmniCAD drawing")
    for operation in changes["operations"]:
        key=operation["id"]
        why=nonempty(operation["reason"],f"{key}.reason")
        if key in chosen or key not in specs or key not in indexed_entities:
            raise ValueError(f"{key}: stale or duplicate revision target")
        chosen.add(key)
        s,e=specs[key],indexed_entities[key]
        kind=operation["op"]
        if kind=="move" and s["type"] in {"line","circle","arc","polyline","text","mtext"}:
            dx,dy=point(operation["delta"],"delta")
            # Dimension anchors are separate specifications; changes that would orphan
            # their geometry need a new manifest and a reviewed redraw of those dimensions.
            if s["type"] not in {"text","mtext"} and any(x["type"] in DIMENSIONS for x in expected["entities"]):
                raise ValueError("Moving geometry in a dimensioned drawing requires explicit dimension remapping")
            e.transform(Matrix44.translate(dx,dy,0))
            for name in ("start","end","center","insert"):
                if name in s:
                    x,y=s[name]
                    s[name]=[x+dx,y+dy]
            if "points" in s:
                s["points"]=[[x+dx,y+dy,*curve] for x,y,*curve in s["points"]]
        elif kind=="set_text" and s["type"] in {"text","mtext"}:
            s["text"]=nonempty(operation["value"],f"{key}.value")
            if s["type"]=="mtext":
                e.text=s["text"]
            else:
                e.dxf.text=s["text"]
        else:
            raise ValueError(f"{key}: unsupported operation for {s['type']}")
        s["source"]+=" | revision: "+why
    validate(expected)
    report=audit(doc,expected)
    if not clean(report):
        raise ValueError(f"Revision failed QA: {report}")
    after=snapshot(doc)
    allowed={"Model:"+key for key in chosen}
    changed={key for key in before.keys()|after.keys() if before.get(key)!=after.get(key)}
    if changed-allowed:
        raise ValueError(f"Revision changed entities outside scope: {sorted(changed-allowed)}")
    outdir.mkdir()  # must be new; no write to source directory contents
    backup=outdir/"baseline.dxf"
    copy_new(drawing,backup)
    if digest(backup) != changes["input_sha256"]:
        raise ValueError("Source changed during revision")
    candidate = outdir/"revision-candidate.dxf"
    save_new(doc, candidate)
    try:
        readback = ezdxf.readfile(candidate)
        report = audit(readback, expected)
        saved = snapshot(readback)
    except Exception as exc:
        write_json(outdir/"revision-failure.json", {"stage": "readback", "error": str(exc)})
        raise
    serialization_changes = sorted(key for key in after.keys() | saved.keys() if after.get(key) != saved.get(key))
    if serialization_changes or not clean(report):
        write_json(outdir/"revision-failure.json", {"stage": "readback", "serialization_changes": serialization_changes,
                                                  "qa": report})
        raise ValueError("Revision readback differs from the verified in-memory drawing")
    revised = outdir/"revised.dxf"
    candidate.rename(revised)
    write_json(outdir/"job.json",expected)
    write_json(outdir/"revision.json",{"changes":changes,"baseline_sha256":digest(backup),
                                     "revised_sha256":digest(revised),"scope_diff":sorted(changed),"qa":report})


def copy_new(source, destination):
    with Path(source).open("rb") as src,Path(destination).open("xb") as dst:
        shutil.copyfileobj(src,dst)


def restore(backup, fingerprint, output):
    if digest(backup)!=fingerprint:
        raise ValueError("Backup fingerprint mismatch")
    copy_new(backup,output)


def lesson(path, category, issue, cause, resolution, evidence):
    fields={k:nonempty(v,k) for k,v in locals().copy().items() if k!="path"}
    with path.open("a",encoding="utf-8",newline="\n") as out:
        out.write(json.dumps({"utc":datetime.now(timezone.utc).isoformat(),**fields},ensure_ascii=False)+"\n")
