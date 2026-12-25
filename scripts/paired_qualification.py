"""Compare two local checkouts in an order-balanced, source-bound experiment."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys


RUNNER=Path(__file__).absolute().with_name("engineering_bench.py")


def snapshot(checkout):
    root=checkout/"src"/"saturncad"
    items={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
           for p in sorted(root.rglob("*"))
           if p.is_file() and p.suffix in (".py",".json",".txt") and "__pycache__" not in p.parts}
    if not {"__init__.py","dxf.py","cli.py","omni_gb_standards.json"} <= items.keys():
        raise ValueError("Expected a complete SaturnCAD source checkout")
    return {"source":hashlib.sha256(json.dumps(items,sort_keys=True).encode()).hexdigest(),
            "files":items}


def write(path,data):
    with path.open("x",encoding="utf8") as stream:
        json.dump(data,stream,ensure_ascii=False,sort_keys=True,indent=2)


def metrics(rows,metric):
    times=[v for row in rows for v in row.get(metric,[])]
    if not times:
        return None
    return {"median":statistics.median(times),"p95":sorted(times)[math.ceil(.95*len(times))-1],"worst":max(times)}


def summarize(rows):
    for r in rows:
        if (r["errors"] or r["attempts"]!=1 or r["failures"] or len(r["times_s"])!=1
                or not math.isfinite(r["times_s"][0]) or r["times_s"][0]<=0):
            raise ValueError("Invalid, missing or failed measurement")
    distinct={r["case"] for r in rows}
    if len(distinct)!=1:
        raise ValueError("Mismatched cases")
    startup=rows[0]["case"].startswith("startup:")
    for key in ("os","ezdxf","font","python"):
        if len({v.get(key) for v in rows})>1:
            raise ValueError("Runtime mismatch")
    if not startup:
        if any(len(r["result_hashes"])!=1 for r in rows) or len({v["result_hashes"][0] for v in rows})!=1:
            raise ValueError("Result digests disagree")
    expected=["A","B","B","A","B","A","A","B"]
    if [r["variant"] for r in rows]!=expected:
        raise ValueError("An ABBA BAAB experiment needs all four pairs")
    pair={"output_hash":None if startup else rows[0]["result_hashes"][0],
          "case":rows[0]["case"],"observations":rows}
    for kind in ("A","B"):
        values=[r for r in rows if r["variant"]==kind]
        pair[kind]={"seconds":metrics(values,"times_s"),"cpu_seconds":metrics(values,"cpu_s"),
                    "peak_mib":max((v["peak_process_mib"] for v in values
                                    if v.get("peak_process_mib") is not None),default=None)}
    pair["median_ratio"]=pair["A"]["seconds"]["median"]/pair["B"]["seconds"]["median"]
    pair["paired_ratios"]=[a["times_s"][0]/b["times_s"][0]
                           for i in range(0,8,2)
                           for a,b in [sorted(rows[i:i+2],key=lambda r:r["variant"])]]
    return pair


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline",type=Path)
    p.add_argument("candidate",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("cases",nargs="+",help="Example: startup:0 roundtrip:1000 plan:10000")
    args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    roots={"A":args.baseline.resolve(),"B":args.candidate.resolve()}
    def identity():
        return {k:snapshot(d) for k,d in roots.items()} | {
            "runner":hashlib.sha256(RUNNER.read_bytes()).hexdigest()}
    ident=identity()
    write(args.output/"sources.json",ident)
    report={"source":{k:ident[k]["source"] for k in roots},"runner":ident["runner"],
            "order":"ABBA BAAB","cases":{}}
    for case in args.cases:
        key,n=case.split(":")
        if key not in {"startup","plan","audit","hatch","roundtrip"} or not n.isdecimal():
            raise ValueError("Unknown workload")
        label=f"{key}-{int(n)}"
        items=[]
        for i,k in enumerate("ABBABAAB"):
            out=args.output/f"{label}-{i+1}-{k}"
            cmd=[sys.executable,"-B",str(RUNNER),str(roots[k]),str(out),case+":1"]
            subprocess.run(cmd,timeout=1900,check=True,stdout=subprocess.DEVNULL)
            row=json.loads((out/(label+".json")).read_bytes()) | {"variant":k}
            items.append(row)
        if identity()!=ident:
            raise ValueError("Source changed during measurement")
        s=summarize(items)
        report["cases"][label]=s
        write(args.output/(label+".json"),s)
        print(label, "median A/B",round(s["median_ratio"],3),flush=True)
    write(args.output/"paired.json",report)


if __name__=="__main__":
    main()
