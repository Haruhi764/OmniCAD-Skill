"""Offline reproducible benchmark of six synthetic drawing workloads."""
import argparse
from collections import Counter
import json
from pathlib import Path
from time import perf_counter

import ezdxf
from saturncad import dxf, mechanical, oqa, records
from saturncad.manifest import load, validate

ROOT = Path(__file__).resolve().parents[1]


def load_json(name):
    return json.loads((ROOT/"examples"/name).read_text(encoding="utf-8"))


def floor_case(tag, count, cols, layer):
    spec = load_json("bracket.json")
    spec["drawing_id"] = tag
    spec["title"] = tag
    spec["entities"] = []
    spec["layers"] = {layer: {"weight": 25}}
    spec["requirements"] = [{"id": "G1", "source": "Synthetic benchmark", "scope": "required",
                              "statement": "Use the reviewed grid geometry", "entities": [f"e{i}" for i in range(count)]}]
    spec["sheet"].update(scale_denominator=100, view_center=[cols*600, ((count+cols-1)//cols)*600])
    for i in range(count):
        x,y=(i%cols)*1200,(i//cols)*1200
        spec["entities"].append({"type":"polyline","id":f"e{i}","layer":layer,
                                 "source":"Synthetic benchmark",
                                 "closed":True,"points":[[x,y],[x+900,y],[x+900,y+800],[x,y+800]]})
    return validate(spec)


def cases():
    return {
        "simple_mechanical": lambda: mechanical.compile_recipe(load_json("shaft-a.json")),
        "engineering_sheet": lambda: load(ROOT/"examples/bracket.json"),
        "complex_mechanical": lambda: mechanical.compile_recipe(load_json("shaft-c.json")),
        "architectural_plan": lambda: floor_case("architecture-grid", 48, 8, "WALL"),
        "civil_detail": lambda: floor_case("civil-grid", 24, 6, "CIVIL"),
        "large_workshop": lambda: floor_case("workshop-grid", 500, 25, "EQUIPMENT"),
    }


def run(out):
    out.mkdir()
    results = {}
    for name, manifest in cases().items():
        start=perf_counter()
        job=manifest()
        prepared=perf_counter()
        path=out/(name+".dxf")
        dxf.save_new(dxf.build(job),path)
        generated=perf_counter()
        readback=ezdxf.readfile(path)
        audit=dxf.audit(readback, job)
        review=oqa.inspect(path, mode="standard", job=job)
        finished=perf_counter()
        passed=records.clean(audit) and not review["coverage"].get("failed")
        results[name]={"seconds":{"input":prepared-start, "build_and_save":generated-prepared,
                                  "reopen_and_audit":finished-generated, "total":finished-start},
                       "model_entities":len(readback.modelspace()),
                       "entity_types":dict(Counter(e.dxftype() for e in readback.modelspace())),
                       "generated_scripts":0, "external_tool_calls":0, "retries":0,
                       "dxf_writes":1, "token_usage":None, "automation_passed":passed,
                       "coverage":review["coverage"]}
    (out/"metrics.json").write_text(json.dumps(results,indent=2)+"\n",encoding="utf-8")
    return all(case["automation_passed"] for case in results.values())


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    raise SystemExit(0 if run(p.parse_args().output) else 1)
