"""Repeatable A/B runner. Use an isolated interpreter and explicit source tree.

Subprocess for each workload. Never writes into a tested checkout. Timings
exclude fixture setup, include file reread when marked roundtrip. Re-run with
the same command against each checkout, alternating order to control drift.
"""
from __future__ import annotations

import argparse
import cProfile
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import pstats
import statistics
import subprocess
import sys
import tempfile
import time


def peak_mib():
    if sys.platform == "win32":
        import ctypes as c
        # PROCESS_MEMORY_COUNTERS contains 2 DWORDs then 8 SIZE_T values.
        class Memory(c.Structure):
            _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32), ("sizes", c.c_size_t*8)]
        data = Memory()
        if c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(data), c.sizeof(data)):
            return round(data.sizes[0] / 2**20, 2)
        return None
    import resource
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss /
                 (2**20 if sys.platform == "darwin" else 1024), 2)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def fixture(size, count=0):
    """Dense field of short members with an unobstructed station chain below it."""
    columns = math.ceil(math.sqrt(size))
    entities = []
    for i in range(size):
        j, k = divmod(i, columns)
        x, y = 2*k, 5 + 2*j
        entities.append(dict(id=f"G{i}", type="line", start=[x,y], end=[x+1,y+1],
                             layer="MEMBER", source="analytic grid"))
    dims = []
    for i in range(count):
        dims.append(f"D{i}")
        entities.append(dict(id=dims[-1], type="linear_dimension", expected=12, layer="DIM",
                             start=[12*i,0], end=[12*i+12,0], base=[12*i,-12],
                             source="station pitch"))
    return dict(version=2, units="mm", title="Member schedule", drawing_id="B-07",
                layers={"MEMBER":{}, "DIM":{"weight":18}}, entities=entities,
                requirements=[dict(id="A",scope="required",source="grid",statement="retain members")],
                sheet=dict(size_mm=[1189,841],view_center=[520,320],scale_denominator=1),
                drafting=dict(profile="mechanical",dimension_layer="DIM",paper="A0",
                              layout=dict(dimensions=dims),critical_layers=["MEMBER"]))


def evaluate(kind, n, reps, profile):
    import ezdxf
    from saturncad import dxf, manifest, draft_layout, draft_audit, records
    from ezdxf.fonts import fonts
    font = next((f for f in ("Arial.ttf","DejaVuSans.ttf","LiberationSans-Regular.ttf")
                 if fonts.font_manager.has_font(f)), "Arial.ttf")
    if kind == "hatch":
        vertices = [[80*math.cos(math.tau*i/n),80*math.sin(math.tau*i/n)] for i in range(n)]
        job = fixture(0) | {"entities":[dict(id="H",type="pattern_hatch",pattern="ANSI31",
                        rings=[vertices],layer="MEMBER",source="circle chord loop")]}
        def call():
            data = manifest.validate(job)
            return len(data["entities"][0]["rings"][0])
    elif kind in ("plan","audit"):
        job = fixture(n, 40) | {"font":font}
        doc = dxf.build(job)
        indexed = dxf.indexed(doc.modelspace())
        def call():
            if kind == "audit":
                return draft_audit.inspect(doc, job, indexed)["findings"]
            work, result = draft_layout.plan(job, doc)
            return [result["unplaced"], result["changes"], len(work["entities"])]
    elif kind == "roundtrip":
        job = fixture(n) | {"font":font}
        def call():
            with tempfile.TemporaryDirectory() as root:
                target = Path(root)/"sheet.dxf"
                doc = dxf.build(job)
                dxf.save_new(doc, target)
                del doc
                reread = ezdxf.readfile(target)
                audit = dxf.audit(reread,job)
                return [records.clean(audit),audit["entity_types"],len(reread.modelspace()),
                        fingerprint([(list(e.dxf.start),list(e.dxf.end)) for e in reread.modelspace()])]
    else:
        raise ValueError(kind)
    elapsed, cpu, outcomes, errors = [], [], [], []
    before = peak_mib()
    # Warm-up & separate profiling do not affect the reported sample.
    if n < 100000:
        call()
    for _ in range(reps):
        gc.collect()
        t0 = time.perf_counter()
        c0 = time.process_time()
        try:
            value = call()
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            continue
        elapsed.append(time.perf_counter()-t0)
        cpu.append(time.process_time()-c0)
        outcomes.append(fingerprint(value))
    peak = peak_mib()
    if profile:
        prof = cProfile.Profile()
        prof.runcall(call)
        with open(profile,"x",encoding="utf8") as output:
            pstats.Stats(prof,stream=output).strip_dirs().sort_stats("cumulative").print_stats(35)
    return {"python":platform.python_version(), "ezdxf":ezdxf.__version__, "font":font,
            "cpu_s":cpu, "times_s":elapsed, "peak_process_mib":peak, "setup_highwater_mib":before,
            "result_hashes":sorted(set(outcomes)),"result_sample":str(value)[:250] if outcomes else "",
            "errors":errors}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("cases",nargs="+",help="hatch:2000:7 plan:10000:7 audit:10000:7 roundtrip:10000:7 startup:0:9")
    p.add_argument("--profile",action="store_true")
    p.add_argument("--child", action="store_true")
    a = p.parse_args()
    src = a.source.resolve()/"src"
    if not (src/"saturncad"/"cli.py").is_file():
        p.error("source must be an SaturnCAD checkout")
    if a.child:
        sys.path.insert(0,str(src))
        k,n,r = a.cases[0].split(":")
        stats = evaluate(k,int(n),int(r),a.dest/(k+"-"+n+".profile") if a.profile else None)
        print(json.dumps(stats))
        return
    a.dest.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, PYTHONPATH=str(src), PYTHONDONTWRITEBYTECODE="1")
    for case in a.cases:
        k,n,r = case.split(":")
        if k == "startup":
            times=[]
            for _ in range(int(r)):
                start = time.perf_counter()
                subprocess.run([sys.executable,"-B","-m","saturncad","--help"], env=env,
                               check=True,cwd=a.dest,stdout=subprocess.DEVNULL,timeout=30)
                times.append(time.perf_counter()-start)
            row = {"times_s":times,"errors":[]}
        else:
            cmd = [sys.executable,"-B",str(Path(__file__).resolve()),str(a.source),str(a.dest),case,"--child"]
            if a.profile:
                cmd.append("--profile")
            result = subprocess.run(cmd,env=env,stdout=subprocess.PIPE,check=True,timeout=1800)
            row = json.loads(result.stdout)
        vals=sorted(row["times_s"])
        row.update(case=case,os=platform.system(),attempts=int(r),failures=len(row["errors"]))
        if vals:
            row.update(median=statistics.median(vals),p95=vals[math.ceil(.95*len(vals))-1],worst=max(vals))
        path=a.dest/(k+"-"+n+".json")
        path.write_text(json.dumps(row,indent=2),encoding="utf8")
        print(case, {key:row.get(key) for key in ("median","p95","peak_process_mib","failures")},flush=True)
        if row["errors"] or len(row.get("result_hashes",[]))>1:
            raise RuntimeError("Read recorded failure or divergent outputs: "+str(path))


if __name__=="__main__":
    main()
