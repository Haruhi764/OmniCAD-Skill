"""Compare an irregular but fully measured dimension chain with a balanced one.

Load actual reopened DXF geometry and count rail changes independently. The
same 16 dimensions, 32 witnesses and 652 mm overall width have to survive.
"""
from pathlib import Path
import argparse
from copy import deepcopy
import math

import ezdxf
from ezdxf.fonts import fonts
from saturncad import dxf, draft_layout, records

from .mechanical import clamp_rail
from .__main__ import empty_directory


def _sample_rail():
    """Localize this synthetic example only. Never substitute a supplied drawing font."""
    job = clamp_rail()
    if fonts.font_manager.has_font(job["font"]):
        return job
    # Minimal Windows and Linux systems often lack Deng. Choose an explicit
    # Latin fixture with the same model, dimension definitions and title cells.
    labels = {"分段夹具定位排": "Clamp rail", "十六联夹块与通长底座": "16 blocks on base",
              "毫米": "mm", "夹块平面": "Plan", "沉孔 Φ18": "Bore Φ18", "正立面": "Front"}
    job["title"] = labels[job["title"]]
    for item in job["entities"]:
        if item["type"] == "text":
            item["text"] = labels.get(item["text"], item["text"])
    for font in ("Arial.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf"):
        if fonts.font_manager.has_font(font):
            job["font"] = font
            return job
    raise ValueError("Alignment example requires Deng, Arial, Liberation Sans or DejaVu Sans")


def irregular():
    job=_sample_rail()
    chain=job["drafting"]["chains"][0]
    keys=chain["dimensions"]
    job["drafting"]["layout"]={"dimensions":keys+[chain["total"]]}
    positions={k:i for i,k in enumerate(keys)}
    for e in job["entities"]:
        if e["id"] in positions:
            e["base"][1]+=(-9,1,6,-4,8,-6,-1,4)[positions[e["id"]]%8]
    return job


def ground_truth(drawing):
    doc=ezdxf.readfile(drawing)
    selected=sorted([e for e in doc.modelspace().query("DIMENSION")
                     if e.dxf.defpoint2.y==e.dxf.defpoint3.y==408
                     and abs(e.dxf.defpoint3.x-e.dxf.defpoint2.x)<100],
                    key=lambda e:e.dxf.defpoint2.x)
    levels=[e.dxf.defpoint.y for e in selected]
    spans=[(e.dxf.defpoint2.x,e.dxf.defpoint3.x) for e in selected]
    widths=[36,42,40,46,36,48,40,38,38,40,48,36,46,40,42,36]
    if (len(selected)!=16 or not all(math.isclose(e.get_measurement(),n,abs_tol=1e-6,rel_tol=0)
                                    for e,n in zip(selected,widths))
            or spans[0][0]!=60 or spans[-1][1]!=712 or any(b!=c for (_,b),(c,_) in zip(spans,spans[1:]))):
        raise ValueError("Dimension chain drift")
    return {"levels":levels,"witness_x":spans,"width_mm":sum(widths),
            "breaks":sum(abs(a-b)>.01 for a,b in zip(levels,levels[1:]))}


def compare(folder):
    out=empty_directory(folder)
    job=irregular()
    planned,trace=draft_layout.plan(job,dxf.build(job),balance_chains=True)
    if trace["unplaced"]:
        raise ValueError(f"Layout blocked: {trace['unplaced'][0]['reason']}")
    restored=deepcopy(planned)
    for previous,item in zip(job["entities"],restored["entities"]):
        if previous["id"] in job["drafting"]["layout"]["dimensions"]:
            item["base"]=previous["base"]
    if job!=restored:
        raise ValueError("Changes outside the approved scope")
    metrics={}
    for name,work in (("original",job),("balanced",planned)):
        path=out/(name+".dxf")
        records.write_json(out/(name+".json"),work)
        dxf.save_new(dxf.build(work),path)
        if not records.clean(dxf.audit(ezdxf.readfile(path),work)):
            raise ValueError("Readback errors")
        metrics[name]=ground_truth(path)|{"sha256":records.digest(path)}
    if (metrics["original"]["witness_x"]!=metrics["balanced"]["witness_x"] or
            metrics["original"]["breaks"]!=15 or metrics["balanced"]["breaks"]!=0):
        raise ValueError("Arrangement regression")
    records.write_json(out/"comparison.json",dict(measurements=metrics,planner=trace))
    return metrics


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    result=compare(parser.parse_args().out)
    print({k:v["breaks"] for k,v in result.items()})
