"""Pair default and bounded audit output on the same persisted corpus.

Measure UTF-8 console bytes, not model tokens. Two ordinary CLI executions
per input, alternating order, with the exact on-disk reports retained.
"""
import argparse
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from time import perf_counter

from saturncad.cli import main as cli


def measure(folder, dest):
    jobs = sorted(folder.glob("*.json"))
    if not jobs:
        raise ValueError("Expected JSON + DXF pairs in the corpus directory")
    dest.mkdir(exist_ok=False)
    rows = []
    for i,job in enumerate(jobs):
        dxf = job.with_suffix(".dxf")
        rec = {"case": job.stem, "dxf_sha256": sha256(dxf.read_bytes()).hexdigest()}
        reports = {}
        for flag in (("full","brief") if i%2 else ("brief","full")):
            target=dest/f"{job.stem}-{flag}.json"
            args=["audit",str(job),str(dxf),"--report",str(target)]
            t = perf_counter()
            with redirect_stdout(StringIO()) as output:
                code = cli(args+(["--brief"] if flag=="brief" else []))
            raw = output.getvalue().encode("utf8")
            rec[flag] = dict(exit_code=code,stdout_bytes=len(raw),seconds=perf_counter()-t)
            reports[flag]=target.read_bytes()
            if flag=="brief":
                summary=json.loads(raw)
        rec["report_sha256"] = sha256(reports["full"]).hexdigest()
        rec["identical"] = (reports["brief"]==reports["full"]
                            and rec["report_sha256"]==summary["report_sha256"]
                            and rec["full"]["exit_code"]==rec["brief"]["exit_code"] in (0,2)
                            and sha256(dxf.read_bytes()).hexdigest()==rec["dxf_sha256"])
        rows.append(rec)
    result={"cases":rows,"tokens":None,
            "stdout_bytes":{k:sum(r[k]["stdout_bytes"] for r in rows) for k in ("full","brief")}}
    (dest/"measurements.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    print(len(rows),result["stdout_bytes"],sum(r["identical"] for r in rows))
    if not all(r["identical"] for r in rows):
        raise ValueError("Report or gate changed. Inspect saved outputs.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sheets",type=Path)
    parser.add_argument("destination",type=Path)
    opt=parser.parse_args()
    measure(opt.sheets,opt.destination)
