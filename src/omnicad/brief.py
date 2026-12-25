"""Bounded command output with an exact link to the full report on disk."""
from collections import Counter
from hashlib import sha256
from itertools import islice
import json

from .records import digest


def _first(values):
    n=len(values)
    return {"count":n,"sample":[str(v)[:100] for v in islice(values,5)],"omitted":max(n-5,0)}


def summarize(command, result, status, path):
    # records.write_json uses precisely this JSON representation and a final LF.
    # Verify the file before reducing what the caller sees. Never change status.
    h=sha256()
    for chunk in json.JSONEncoder(ensure_ascii=False,indent=2).iterencode(result):
        h.update(chunk.encode("utf8"))
    h.update(b"\n")
    if digest(path)!=h.hexdigest():
        raise ValueError("Saved report changed before summary. Preserve it for review.")
    reply={"operation":command,"report":str(path),"report_sha256":h.hexdigest(),
           "exit_code":status,"release_authorized":False}
    if command=="audit":
        qa,trace=result["qa"],result["trace"]
        flags=("unexpected_ids","untagged_model_entities","layers_bad","sheet_errors",
               "duplicates","possible_text_overlaps","audit_errors","audit_fixes","internal_notes")
        reply.update(checks_clear=trace["checks_clear"],candidate_ready=trace["candidate_ready"],
                     missing_formats=trace["missing_formats"],blocking=_first(trace["blocking_requirements"]),
                     entity_errors=_first(qa["entity_errors"]),units_match=qa.get("units_match",qa["units_mm"]),
                     measurement_match=qa["measurement_match"],
                     paper_ok=result["paper"]["paper_and_crop_ok"] if result["paper"] else None,
                     alerts={k:(len(qa[k]) if isinstance(qa[k],(dict,list)) else qa[k]) for k in flags if qa.get(k)},
                     drafting=dict(Counter(f["check"] for f in qa.get("drafting",{}).get("findings",[]))))
    else:
        rows=result["rows"]
        reply.update(coverage=dict(Counter(row["state"] for row in rows)),
                     failed=_first([r["check"] for r in rows if r["state"]=="failed"]),
                     pending=_first([r["check"] for r in rows if r["state"] not in ("passed","failed")]))
        if command=="accept":
            reply.update(verdict=result["verdict"],hard_failures=_first(result["hard_failures"]),
                         hard_pending=_first(result["hard_pending"]))
    return reply
