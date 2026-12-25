"""Create reproducible, synthetic inputs for the V1.3 native and layout matrix."""
import argparse
from pathlib import Path

from benchmark_rc2 import floor_case, load_json
from saturncad import mechanical, records
from saturncad.manifest import validate


def entity(kind, name, layer, **fields):
    return {"type":kind,"id":name,"layer":layer,"source":"Qualification fixture",**fields}


def rectangle(name,x,y,w,h,layer="PART"):
    return entity("polyline",name,layer,points=[[x,y],[x+w,y],[x+w,y+h],[x,y+h]],closed=True)


def linear(name,a,b,y):
    return entity("linear_dimension",name,"DIMS",start=[a,0],end=[b,0],base=[0,y],expected=b-a)


def job(name, title, profile, entities, font):
    return {"version":2,"units":"mm","title":title,"drawing_id":name,"font":font,
            "layers":{"PART":{"weight":35},"DIMS":{"weight":18},"LABEL":{"weight":18}},
            "sheet":{"size_mm":[420,297],"view_center":[50,25],"scale_denominator":1},
            "required_formats":["dxf","dwg","pdf"],"entities":entities,
            "requirements":[{"id":"geometry","scope":"required","source":"Qualification fixture",
                "statement":"Keep the approved object geometry","entities":[e["id"] for e in entities]}],
            "drafting":{"profile":profile,"paper":"A3","dimension_layer":"DIMS"}}


def dense(font):
    values = [0,10,12,17,23,46,66,85,100]
    spans = [linear(f"span-{i}",a,b,-8) for i,(a,b) in enumerate(zip(values,values[1:]))]
    part = rectangle("plate",0,0,100,32)
    work = job("C-13","Dimension layout fixture","mechanical",[part,*spans,linear("total",0,100,-8)],font)
    dims = [span["id"] for span in spans]
    work["drafting"].update(chains=[{"id":"lower-edge","dimensions":dims,"total":"total"}],
                            required_dimensions=[*dims,"total"],
                            layout={"dimensions":[*dims,"total"],"max_lanes":12})
    return work


def native_dimensions(font):
    entities = [
        entity("line","leg-x","PART",start=[0,20],end=[30,20]),
        entity("line","leg-y","PART",start=[0,20],end=[0,45]),
        entity("line","aligned-edge","PART",start=[-60,-35],end=[-30,5]),
        entity("circle","hole-1","PART",center=[65,20],radius=9),
        entity("circle","hole-2","PART",center=[125,20],radius=12),
        entity("angular_dimension","angle","DIMS",start=[30,20],end=[0,45],center=[0,20],base=[25,45],expected=90),
        entity("aligned_dimension","true-aligned","DIMS",start=[-60,-35],end=[-30,5],base=[-53,0],expected=50),
        entity("radius_dimension","radius","DIMS",center=[65,20],radius=9,angle=35,expected=9),
        entity("diameter_dimension","diameter","DIMS",center=[125,20],radius=12,angle=42,expected=24),
    ]
    return job("C-13B","Native angle and diameters","mechanical",entities,font)


def flow(font):
    items = [rectangle("n1",0,0,27,15),rectangle("n2",40,0,28,15),rectangle("n3",84,0,29,15),
             entity("leader","e1","DIMS",points=[[40,7.5],[27,7.5]]),
             entity("leader","e2","DIMS",points=[[84,7.5],[68,7.5]]),
             entity("text","t1","LABEL",text="Wash",insert=[4,6],height=3),
             entity("text","t2","LABEL",text="Inspect",insert=[43,6],height=3),
             entity("text","t3","LABEL",text="Pack",insert=[89,6],height=3)]
    work = job("F-13","Process order fixture","food-process",items,font)
    work["drafting"]["flow"] = [
        {"from":"n1","to":"n2","connector":"e1","label":"t2"},
        {"from":"n2","to":"n3","connector":"e2","label":"t3"},
    ]
    return work


def write(directory,font):
    directory.mkdir()
    cases = {name:mechanical.compile_recipe(load_json(filename)) for name,filename in
             (("A-shaft","shaft-a.json"),("B-flange","flange-b.json"))}
    for name in cases:
        cases[name]["drafting"] = {"profile":"mechanical"}
    for name, count, cols, layer, profile in (
        ("D-architectural",48,8,"WALL","architecture"),("D-civil",24,6,"CIVIL","civil"),
        ("E-workshop",500,25,"EQUIPMENT","workshop-layout"),
    ):
        work = floor_case(name,count,cols,layer)
        work["required_formats"] = ["dxf","dwg","pdf"]
        work["drafting"] = {"profile":profile}
        cases[name] = work
    cases.update({"C-dense":dense(font),"C-native-dimensions":native_dimensions(font),"F-flow":flow(font)})
    for name,work in cases.items():
        work["font"] = font
        records.write_json(directory/(name+".json"),validate(work))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--font",default="Arial.ttf")
    args = parser.parse_args()
    write(args.directory,args.font)
