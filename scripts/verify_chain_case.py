"""Run a saved-file annotation differential with one controlled fault.

Run in the project root after installation. Only synthetic fixture files in
a new output directory are used. The broken copy is kept under _INTERNAL_REVIEW.
"""
from pathlib import Path
import argparse
import json
import subprocess
import sys

import ezdxf


def call(log,args,expected):
    with log.open("xb") as f:
        v=subprocess.run([sys.executable,"-B","-X","utf8","-m",*map(str,args)],
                         stdout=f,stderr=subprocess.STDOUT,timeout=120)
    if v.returncode != expected:
        raise ValueError(f"Unexpected exit code {v.returncode}, inspect {log.name}")
    return v.returncode


def run(output):
    from examples.engineering.alignment import ground_truth
    from saturncad import dxf, records
    output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    internal=output/"_INTERNAL_REVIEW"
    internal.mkdir()
    chain=internal/"chain"
    composition=internal/"compose"
    call(internal/"source.log",["examples.engineering.alignment",chain],0)
    original=chain/"original.dxf"
    original_hash=records.digest(original)
    job=chain/"original.json"
    call(internal/"compose.log",["saturncad","compose",job,composition,"--balance-chains"],0)
    code=composition/"candidate.dxf"
    digest=records.digest(code)
    meta=composition/"_INTERNAL_REVIEW"
    staged=json.loads((meta/"checks.json").read_bytes())
    check=json.loads((internal/"compose.log").read_bytes())
    if (staged["status"]!="staged_check" or staged["dxf_sha256"]!=digest or
            check["dxf_sha256"]!=digest or check["status"]!="checked_for_review" or
            check["approval"] or check["scope"]["added"] or check["scope"]["removed"]):
        raise ValueError("Drawing is not a verified technical candidate")
    before,after=map(ground_truth,[original,code])
    if (before["witness_x"]!=after["witness_x"] or before["width_mm"]!=after["width_mm"]
            or before["breaks"] != 15 or after["breaks"] != 0):
        raise ValueError("Saved drawing does not implement the approved chain")
    # Mutate only the display block of one dimension on an expendable copy.
    broken=internal/"missing-stroke.dxf"
    doc=ezdxf.readfile(code)
    dim=dxf.indexed(doc.modelspace())["plan.width.2"]
    measure=dim.get_measurement()
    block=dim.get_geometry_block()
    lines=block.query("LINE")
    targets=[e for e in lines if e.dxf.start.y==e.dxf.end.y]
    if not targets or measure!=42:
        raise ValueError("Unexpected fixture geometry")
    for e in targets:
        block.delete_entity(e)
    dxf.save_new(doc,broken)
    if dxf.indexed(ezdxf.readfile(broken).modelspace())["plan.width.2"].get_measurement()!=measure:
        raise ValueError("Mutation touched the measurement")
    outcomes={}
    for sample,path,expected in (("saved",code,0),("fault",broken,2)):
        proof=internal/(sample+".json")
        status=call(internal/(sample+".log"),["saturncad","inspect-engineering",path,
                    "--job",meta/"job.json","--views","--reflow","--report",proof],expected)
        r=json.loads(proof.read_bytes())
        summary=r["summary"]
        if summary["sha256"]!=records.digest(path) or summary["approval"]:
            raise ValueError("Invalid file or authority binding")
        changes={item["id"]:item["differences"] for item in r["reflow"]["items"] if item["differences"]}
        good={} if sample=="saved" else {"plan.width.2":["strokes"]}
        if not summary["manifest"]["clean"] or changes!=good or (
                ("dimension_regeneration" in summary["blockers"]) != (sample=="fault")):
            raise ValueError(f"Fault localization failed. Inspect {proof.name}")
        outcomes[sample]=dict(exit=status,sha256=summary["sha256"],changes=changes,
                              regeneration=summary["linear_regeneration"],state=summary["state"])
    if digest!=records.digest(code) or original_hash!=records.digest(original):
        raise ValueError("Original or candidate changed")
    result=dict(input_sha256=original_hash,before=before,after=after,measured_mm=measure,
                removed_strokes=len(targets),results=outcomes,human_approval=False,native=False)
    records.write_json(internal/"summary.json",result)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    data=run(parser.parse_args().output)
    print(json.dumps(data["results"],ensure_ascii=False,indent=2))
