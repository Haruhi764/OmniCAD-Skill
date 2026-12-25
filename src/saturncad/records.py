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


# The closure of DXF build + audit also participates in native publication.
# The test suite independently walks relative imports to guard this inventory.
DRAWING_INPUTS = (
    "dxf.py", "manifest.py", "annotations.py", "dimensions.py", "omnigb.py",
    "formal.py", "dxf_io.py", "primitives.py", "units.py", "records.py",
    "draft_audit.py", "draft_layout.py", "spatial.py", "planning.py",
    "regions.py", "topology_entities.py", "topology_geometry.py", "reflow.py",
    "omni_gb_standards.json", "region_precision.py", "chain_layout.py", "leader_tokens.py", "print_contract.py",
)


def drawing_checkpoint(job, path):
    """Fingerprint the loaded manifest, builder and libraries used by its proof."""
    import ezdxf
    root=Path(__file__).parent
    spec=json.dumps(job,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
    return {"manifest_sha256":sha256(spec).hexdigest(), "drawing":str(path.resolve()),
            "ezdxf_version":ezdxf.__version__, "builder":{name:digest(root/name) for name in DRAWING_INPUTS}}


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


def _move_fields(entity, spec, dx, dy):
    """Translate planar data without introducing default extrusion or rotation tags."""
    kind = spec["type"]
    if kind == "mtext":
        entity.dxf.insert += (dx, dy, 0)
        return ["attr.insert"]
    if kind == "polyline":
        points = [(x+dx, y+dy, start, end, bulge)
                  for x, y, start, end, bulge in entity.get_points("xyseb")]
        entity.set_points(points, format="xyseb")
        return ["vertices.xy"]
    entity.translate(dx, dy, 0)
    if kind == "text":
        return ["attr.insert", "attr.align_point"] if entity.dxf.hasattr("align_point") else ["attr.insert"]
    return ["attr.start", "attr.end"] if kind == "line" else ["attr.center"]


def _operation_mismatches(source, wire, fields, edits):
    """Check the exact requested XY delta or text, even inside authorized fields."""
    mismatches = []
    for handle, names in fields.items():
        op = edits[handle]
        for name in names:
            old = source["entities"][handle][name]
            lost_delta = False
            if op["op"] == "set_text":
                expected = op["value"]
            else:
                dx, dy = op["delta"]
                # A nonzero step can round away at large drawing coordinates.
                points = old if name == "vertices.xy" else (old,)
                lost_delta = any((dx and p[0]+dx == p[0]) or (dy and p[1]+dy == p[1]) for p in points)
                if name == "vertices.xy":
                    expected = [[x+dx, y+dy] for x, y in old]
                else:
                    expected = [old[0]+dx, old[1]+dy, *old[2:]]
            if lost_delta or wire["entities"].get(handle, {}).get(name) != expected:
                mismatches.append([handle, name])
    return mismatches


def _edits(changes, specs, ids):
    edits = {}
    if not changes["operations"]:
        raise ValueError("Revision has no operations")
    for op in changes["operations"]:
        key, kind = op["id"], op["op"]
        nonempty(op["reason"], f"{key}.reason")
        if key not in specs or key not in ids or ids[key].dxf.handle in edits:
            raise ValueError(f"{key}: stale or duplicate revision target")
        entity_type = specs[key]["type"]
        if kind == "move" and entity_type in {"line", "circle", "arc", "polyline", "text", "mtext"}:
            point(op["delta"], "delta")
            field = "delta"
        elif kind == "set_text" and entity_type in {"text", "mtext"}:
            nonempty(op["value"], f"{key}.value")
            if ids[key].has_extension_dict and "ACAD_FIELD" in ids[key].get_extension_dict():
                raise ValueError(f"{key}: review the dynamic text field instead of editing its cached value")
            field = "value"
        else:
            raise ValueError(f"{key}: unsupported operation for {entity_type}")
        if set(op) - {"op", "id", "reason", field}:
            raise ValueError(f"{key}: unexpected fields for {kind}")
        edits[ids[key].dxf.handle] = op
    return edits


def _text_controls(value, multiline):
    """A wording change must not introduce new CAD fields or inline styles."""
    import re
    from ezdxf.tools.text import MTextParser, TokenType

    if re.search(r"%<.*?>%", value):
        raise ValueError("Dynamic text fields require a reviewed redraw")
    styles = re.findall(r"%%[uUoOkK]", value)
    if multiline:
        previous = None
        for token in MTextParser(value, yield_property_commands=True):
            if token.type in {TokenType.PROPERTIES_CHANGED, TokenType.NEW_COLUMN, TokenType.WRAP_AT_DIMLINE}:
                styles.append((token.type.name, token.data))
            elif token.type in {TokenType.WORD, TokenType.STACK} and token.ctx != previous:
                # Braces can end a style without another property command.
                styles.append(token.ctx)
                previous = token.ctx
            if token.type == TokenType.STACK:
                styles.append(("stack", token.data[-1]))
    return styles


def _apply_edits(edits, specs, ids):
    fields = {}
    for handle, op in edits.items():
        key = op["id"]
        s, e = specs[key], ids[key]
        if op["op"] == "move":
            dx, dy = point(op["delta"], "delta")
            fields[handle] = _move_fields(e, s, dx, dy)
            for name in ("start", "end", "center", "insert"):
                if name in s:
                    x, y = s[name]
                    s[name] = [x+dx, y+dy]
            if "points" in s:
                s["points"] = [[x+dx, y+dy, *curve] for x, y, *curve in s["points"]]
        else:
            multiline = s["type"] == "mtext"
            if _text_controls(s["text"], multiline) != _text_controls(op["value"], multiline):
                raise ValueError(f"{key}: set_text cannot change inline formatting")
            s["text"] = op["value"]
            if multiline:
                e.text = s["text"]
                fields[handle] = ["mtext.content"]
            else:
                e.dxf.text = s["text"]
                fields[handle] = ["attr.text"]
        s["source"] += " | revision: " + op["reason"]
    return fields


def _different(a, b):
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def revise(job,doc,drawing,changes,outdir):
    """Create a reversible local candidate without editing the caller's objects."""
    from . import fidelity
    from .dxf import audit, indexed
    from .intent import snapshot
    from .revision_impact import Review
    from .revision_io import RevisionFiles

    job, changes = deepcopy(job), deepcopy(changes)
    fingerprint = changes["input_sha256"]
    if digest(drawing) != fingerprint:
        raise ValueError("Revision has a stale baseline fingerprint")
    original, source = fidelity.read_snapshot(drawing)
    if source["sha256"] != fingerprint:
        raise ValueError("Source changed during revision")
    if not clean(audit(original, job)):
        raise ValueError("Baseline failed preflight; revisions require a matching SaturnCAD drawing")
    original_ids = indexed(original.modelspace())
    expected = deepcopy(job)
    specs = {s["id"]: s for s in expected["entities"]}
    edits = _edits(changes, specs, original_ids)
    review = Review(original, source, job, edits)
    baseline = snapshot(original)
    source_handles = {k: e.dxf.handle for k, e in original_ids.items()}
    del original_ids, original
    files = RevisionFiles(drawing, fingerprint, outdir)
    files.details["impact"] = review.report

    # Audit and transforms can both mutate a Drawing. Use an isolated copy,
    # retaining the caller's in-memory state for comparison with the real file.
    work = deepcopy(doc)
    preflight = audit(work, job)
    ids = indexed(work.modelspace())
    if {k: e.dxf.handle for k, e in ids.items()} != source_handles:
        raise ValueError("Working document IDs do not match the source handles")
    if not clean(preflight):
        # Keep diagnostics for a dirty working copy, without applying any edit.
        with files:
            files.save(work)
            files.details.update(qa=preflight, fidelity=fidelity.compare(source, fidelity.snapshot(files.candidate)))
            raise ValueError("Revision readback differs from the source before edits")
    before = snapshot(work)
    fields = _apply_edits(edits, specs, ids)
    validate(expected)
    report = audit(work, expected)
    if not clean(report):
        raise ValueError(f"Revision failed QA: {report}")
    after = snapshot(work)
    allowed = {"Model:" + op["id"] for op in edits.values()}
    outside = set(_different(before, after)) - allowed
    if outside:
        raise ValueError(f"Revision changed entities outside scope: {sorted(outside)}")
    del before, ids

    with files:
        files.save(work)
        del work
        readback, wire = fidelity.read_snapshot(files.candidate)
        evidence = fidelity.compare(source, wire, fields)
        mismatches = _operation_mismatches(source, wire, fields, edits)
        report = audit(readback, expected)
        saved = snapshot(readback)
        serialization_changes = _different(after, saved)
        scope = _different(baseline, saved)
        files.details.update(fidelity=evidence, qa=report, operation_mismatches=mismatches,
                             serialization_changes=serialization_changes, scope_diff=scope)
        if (serialization_changes or set(scope) - allowed or mismatches or not clean(report)
                or not evidence["observed_field_scope_clear"]):
            raise ValueError("Revision readback differs from the verified in-memory drawing")
        files.stage = "impact"
        review.readback(readback, expected)
        files.publish(expected, {"changes": changes, "baseline_sha256": fingerprint,
                                 "baseline_manifest_sha256": specification_digest(job),
                                 "revised_sha256": wire["sha256"], "scope_diff": scope,
                                 "qa": report, "fidelity": evidence, "impact": review.report,
                                 "human_review_required": True})


def copy_new(source, destination):
    with Path(source).open("rb") as src,Path(destination).open("xb") as dst:
        shutil.copyfileobj(src,dst)


def restore(backup, fingerprint, output):
    from .revision_io import verified_copy
    verified_copy(backup, fingerprint, output)


def lesson(path, category, issue, cause, resolution, evidence):
    fields={k:nonempty(v,k) for k,v in locals().copy().items() if k!="path"}
    with path.open("a",encoding="utf-8",newline="\n") as out:
        out.write(json.dumps({"utc":datetime.now(timezone.utc).isoformat(),**fields},ensure_ascii=False)+"\n")
