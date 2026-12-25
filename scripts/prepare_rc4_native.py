"""Create synthetic CAD acceptance inputs in a new directory, without starting CAD."""
import argparse
from copy import deepcopy
from pathlib import Path

from saturncad import dxf, records
from saturncad.manifest import load
from saturncad.units import MM


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    seed=load(Path(__file__).resolve().parents[1]/"examples/bracket.json")
    seed["version"]=2
    specs=[
        {"id":"rc4-hatch","type":"pattern_hatch","pattern":"ANSI31","angle":17,
         "rings":[[[240,5],[290,5],[290,35],[240,35]],[[251,10],[260,10],[260,18],[251,18]]]},
        {"id":"rc4-ellipse","type":"ellipse","center":[288,45],"major_axis":[12,3],"ratio":.5},
        {"id":"rc4-spline","type":"spline","points":[[241,55],[249,61],[263,58],[275,64]]},
        {"id":"rc4-leader","type":"leader","points":[[240,69],[259,76],[272,76]]},
        {"id":"rc4-mleader","type":"mleader","text":r"验收 Ø25\P两条引线","height":2.5,"arrow_size":1.2,
         "insert":[268,110],"align":"center","leaders":[{"side":"left","points":[[215,84],[236,98]]},
                                                        {"side":"right","points":[[305,85],[298,102]]}]},
    ]
    seed["entities"].extend([spec|{"source":"Synthetic RC4 acceptance","layer":next(iter(seed["layers"]))}
                            for spec in specs])
    seed["requirements"].append({"id":"RC4","scope":"required","source":"Synthetic RC4 acceptance",
                                 "statement":"Retain the five native fixture entities and their attributes",
                                 "entities":[spec["id"] for spec in specs]})
    args.output.mkdir()
    for unit,factor in MM.items():
        job=deepcopy(seed)
        job.update(units=unit,display_units="cm")
        for spec in job["entities"]:
            for key in ("start","end","base","center","insert","major_axis"):
                if key in spec:
                    spec[key]=[value/factor for value in spec[key]]
            for key in ("height","radius","expected","arrow_size"):
                if key in spec:
                    spec[key]/=factor
            for entry in [spec,*spec.get("leaders",[])]:
                if "points" in entry:
                    entry["points"]=[[x/factor,y/factor] for x,y in entry["points"]]
            if "rings" in spec:
                spec["rings"]=[[[x/factor,y/factor] for x,y in ring] for ring in spec["rings"]]
        job["sheet"]["view_center"]=[x/factor for x in job["sheet"]["view_center"]]
        drawing=dxf.build(job)
        audit=dxf.audit(drawing,job)
        if not records.clean(audit):
            raise ValueError(f"Fixture failed build audit for {unit}: {audit}")
        records.write_json(args.output/f"{unit}.json",job)
        path=args.output/f"{unit}.dxf"
        dxf.save_new(drawing,path)
        print(f"{unit}: {records.digest(path)}")


if __name__=="__main__":
    main()
