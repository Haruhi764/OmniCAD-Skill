"""One bounded local transaction from a reviewed job to a reopened DXF candidate.

No arbitrary source drawing, implicit change in design, native write or approval.
Only the final no-clobber install exposes a drawing outside the evidence folder.
"""
from collections import Counter
from copy import deepcopy
from pathlib import Path

import ezdxf

from . import draft_layout, dxf, intent, manifest, records
from .revision_io import _install, _metadata


class Withhold(ValueError):
    pass


def _check(condition, reason):
    if not condition:
        raise Withhold(reason)


def _allowed(before, after):
    restored=deepcopy(after)
    layout=before["drafting"].get("layout",{})
    dims=set(layout.get("dimensions",[]))
    leaders=set(layout.get("leaders",[]))
    changes={}
    for old, item in zip(before["entities"],restored["entities"]):
        key=old["id"]
        if key in dims:
            field="base"
        elif key in leaders:
            field="points"
            _check([old[field][i] for i in (0,-1)]==[item[field][i] for i in (0,-1)],"leader_port_changed")
        else:
            continue
        if old[field]!=item[field]:
            changes[key]=field
        item[field]=old[field]
    _check(records.specification_digest(before)==records.specification_digest(restored),"unapproved_manifest_change")
    return changes


def _scope(source, candidate, changes):
    """Check serialized entities separately from declared JSON changes."""
    report=intent.compare_drawings(source,candidate,["Model:"+k for k in changes])
    old=dxf.indexed(source.modelspace())
    new=dxf.indexed(candidate.modelspace())
    _check(list(old)==list(new),"unexpected_model_sequence")
    _check(report["scope_verified"],"unexpected_drawing_change")
    for key,field in changes.items():
        a,b=old[key],new[key]
        if field=="base":
            _check(a.dxftype()==b.dxftype()=="DIMENSION","dimension_type_changed")
            for name in ("dimtype","defpoint2","defpoint3","angle","text","layer","dimstyle","extrusion"):
                _check(a.dxf.get(name)==b.dxf.get(name),"changed_witness_or_style:"+key)
            _check(a.get_measurement()==b.get_measurement() and
                   a.override().dimstyle_attribs==b.override().dimstyle_attribs,
                   "changed_measurement_or_override:"+key)
        else:
            _check(a.dxftype()==b.dxftype()=="LEADER","leader_type_changed")
            _check(all(a.vertices[i]==b.vertices[i] for i in (0,-1)),"leader_port_changed:"+key)
    return report


def _findings(audit):
    return Counter((item["severity"],item["check"]) for item in audit.get("drafting",{}).get("findings",()))


def _identities(audit):
    # Matching counts can hide a warning transferred to another component.
    return Counter(records.specification_digest(item)
                   for item in audit.get("drafting",{}).get("findings",()))


def _issues(audit):
    return {"clean":records.clean(audit),"entity_errors":len(audit["entity_errors"]),
            "findings":{level+"."+key:n for (level,key),n in _findings(audit).items()}}


def _layout(job, internal, stage, balanced, trace):
    before=internal/"before.dxf"
    mark=records.specification_digest(job)
    dxf.save_new(dxf.build(job),before)
    trace["before_sha256"]=records.digest(before)
    source=ezdxf.readfile(before)
    original=dxf.audit(source,job)
    _metadata(internal/"before.json",original)
    trace["before"]=_issues(original)
    # An auditor may repair in memory. Such a source is not admissible here.
    _check(not original["audit_errors"] and not original["audit_fixes"],"invalid_baseline")
    proposed,evidence=draft_layout.plan(job,source,balance_chains=balanced)
    _metadata(internal/"plan.json",evidence)
    trace["unplaced"]=evidence["unplaced"][:8]
    _check(not evidence["unplaced"],"no_clear_plan")
    _check(records.specification_digest(job)==mark,"planner_mutated_input")
    changed=_allowed(job,proposed)
    _check(changed=={r["id"]:r["field"] for r in evidence["changes"]},"planner_trace_changed")
    trace["changes"]=len(changed)
    if changed:
        dxf.save_new(dxf.build(manifest.validate(proposed)),stage)
    else:
        records.copy_new(before,stage)
    fingerprint=records.digest(stage)
    actual=ezdxf.readfile(stage)
    trace["scope"]=_scope(source,actual,changed)
    audit=dxf.audit(actual,proposed)
    _metadata(internal/"after.json",audit)
    trace["after"]=_issues(audit)
    _check(records.clean(audit),"readback_failed")
    _check(not (_identities(audit)-_identities(original)),"new_drafting_findings")
    _check(records.digest(before)==trace["before_sha256"],"baseline_changed")
    return proposed, audit, fingerprint


def _dimensions(job, internal, stage, request, seed, trace):
    from .dimension_proposal import propose, verify_readback
    updated, plan=propose(job,request,drawing=seed,scratch=internal)
    _metadata(internal/"plan.json",plan)
    dxf.save_new(dxf.build(updated),stage)
    fingerprint=records.digest(stage)
    evidence=verify_readback(job,request,stage,drawing=seed,scratch=internal)
    _check(evidence["output_dxf_sha256"]==fingerprint,"readback_changed")
    _metadata(internal/"rebind.json",evidence)
    trace["changes"]=len(evidence["dimensions"])
    trace["original_model_sha256"]=evidence["original_model_sha256"]
    audit=dxf.audit(ezdxf.readfile(stage),updated)
    trace["after"]=_issues(audit)
    _metadata(internal/"after.json",audit)
    _check(records.clean(audit),"readback_failed")
    return updated,audit,fingerprint


def compose(source, output, *, balance=False, request=None, seed=None):
    """Never overwrite or resume a failed attempt. Return short, actionable status."""
    if seed and not request:
        raise ValueError("A source DXF requires a bound dimension request. Use revise for edits.")
    if balance and request:
        raise ValueError("Do not move existing annotations while adding new ones")
    inputs={"job":Path(source)}
    if request:
        inputs["request"]=Path(request)
    if seed:
        inputs["drawing"]=Path(seed)
    hashes={k:records.digest(p) for k,p in inputs.items()}
    job=manifest.load(inputs["job"])
    if not request and "drafting" not in job:
        raise ValueError("Review a drafting profile or use build for a legacy job")
    root=Path(output)
    root.mkdir()
    internal=root/"_INTERNAL_REVIEW"
    internal.mkdir()
    stage=internal/"pending.dxf"
    summary={"schema":"saturncad.compose.v1","inputs":hashes,
             "mode":"dimension_request" if request else "declared_layout",
             "approval":False,"native_execution":False,"human_review":"required"}
    final=root/"candidate.dxf"
    try:
        if request:
            updated,audit,fingerprint=_dimensions(job,internal,stage,request,seed,summary)
        else:
            updated,audit,fingerprint=_layout(job,internal,stage,balance,summary)
        from .reflow import preflight
        regen=preflight(stage,updated,fingerprint)
        if regen:
            summary["regeneration_sha256"]=_metadata(internal/"regeneration.json",regen)
            summary["regeneration"]=regen["counts"]
            _check(regen["matches"],"dimension_regeneration")
        facts=records.trace(updated,audit,{"dxf":fingerprint})
        _metadata(internal/"requirements.json",facts)
        manifest_path=internal/"job.json"
        manifest_hash=_metadata(manifest_path,updated)
        summary.update(dxf_sha256=fingerprint,job_sha256=manifest_hash,
                       pending_requirements=facts["blocking_requirements"],
                       missing_formats=facts["missing_formats"],status="staged_check")
        proof=_metadata(internal/"checks.json",summary)
        _check(all(records.digest(p)==hashes[k] for k,p in inputs.items()),"input_changed")
        _check(not stage.is_symlink() and not manifest_path.is_symlink() and
               records.digest(stage)==fingerprint and
               records.digest(manifest_path)==manifest_hash and
               records.digest(internal/"checks.json")==proof and
               (not regen or records.digest(internal/"regeneration.json")==summary["regeneration_sha256"]),
               "staged_output_changed")
        _install(stage,final)
    except (OSError,ValueError,KeyError,ArithmeticError,ezdxf.DXFError) as exc:
        summary.update(status="withheld",reason=str(exc),error=type(exc).__name__)
        records.write_json(internal/"failure.json",summary)
        if not isinstance(exc,ValueError):
            raise
        return summary
    return summary | {"status":"checked_for_review","output":str(final),
                      "job":str(manifest_path),"review":str(internal)}
