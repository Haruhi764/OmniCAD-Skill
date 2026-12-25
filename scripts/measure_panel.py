"""Measure three six-inch pitches on the ORIGINAL I-01 benchmark from exported files.

Compares the vector tick marks to a 144 dpi Poppler render and to the actual
DXF circle centers. This checks a specific panel, not arbitrary PDF semantics.
"""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from itertools import pairwise
import json,math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import ezdxf
from PIL import Image
from saturncad.reference_pdf import extract


def require(value, what):
    if not value:
        raise ValueError(what)


def ticks(paths):
    bands={}
    for kind,points in paths:
        if kind!="line":
            continue
        (x,y),(xx,yy)=points
        if abs(x-xx)<.01 and 6.3<abs(yy-y)<6.9:
            bands.setdefault(round((y+yy)/2,1),[]).append(x)
    rows=[(y,sorted(xs)) for y,xs in sorted(bands.items()) if len(xs)==20]
    require(len(rows)==2,"missing the two complete tick rows")
    require(all(abs(a-b)<.2 for a,b in zip(rows[0][1],rows[1][1])),"unequal tick stations")
    return rows


def model(readback):
    d=ezdxf.readfile(readback)
    require(d.units==1,"readback is not in inches")
    paper=d.layouts.active_layout()
    require(paper.dxf.plot_paper_units==0,"paper not in inches")
    view,=[v for v in paper.query("VIEWPORT") if v.dxf.id!=1]
    ratio=view.dxf.height/view.dxf.view_height
    require(abs(ratio-1/12)<1.e-10,"viewport conversion")
    holes=Counter((round(c.dxf.center.x,5),round(c.dxf.center.y,5)) for c in d.modelspace().query("CIRCLE"))
    xs,ys=[sorted(set(p[i] for p in holes)) for i in (0,1)]
    require((len(xs),len(ys))==(20,12) and all(holes[x,y]==1 for x in xs for y in ys),"port distribution")
    require(all(b-a==6 for v in (xs,ys) for a,b in pairwise(v)),"nominal pitch")
    return {"circles":len(holes),"viewport_custom_scale":ratio,"inches":xs[3]-xs[0],
            "model_entities":len(d.modelspace()),"paper_units":paper.dxf.plot_paper_units}


def plotted(pdf):
    data=extract(pdf)
    w,h=data["page_size_pt"]
    require(abs(w-17*72)<.05 and abs(h-11*72)<.05,"ANSI B media")
    require(data["crop_size_pt"]==data["media_size_pt"],"cropped media")
    pairs=ticks(data["paths"])
    # Each row yields 17 independent positions for an 18 inch nominal span.
    # The overlapping spans are correlated and are not statistical replicates.
    gaps=[b-a for _,xs in pairs for a,b in zip(xs,xs[3:])]
    millimeters=[p*25.4/72 for p in gaps]
    require(all(abs(mm-38.1)<.10 for mm in millimeters),"three-pitch vector measure")
    with TemporaryDirectory() as td:
        stem=Path(td)/"read"
        subprocess.run(["pdftoppm","-singlefile","-gray","-r","144",str(pdf.resolve()),str(stem)],
                       check=True,timeout=40)
        im=Image.open(BytesIO(stem.with_suffix(".pgm").read_bytes()))
        require(im.size==(2448,1584),"raster media")
        px=[]
        for y,row in pairs:
            # Sample through the free end of each vertical tick, away from the rim.
            height=int((h-y)*2)+(-4 if y>h/2 else 4)
            coords=[]
            for x in row:
                near=range(round(2*x)-4,round(2*x)+5)
                ink=[i for i in near if im.getpixel((i,height))<200]
                require(0<len(ink)<6,"missing or merged tick")
                coords.append(sum(ink)/len(ink))
            px.extend(b-a for a,b in zip(coords,coords[3:]))
        require(all(abs(item-216)<=1 for item in px),"printed pitch deviation over one pixel")
    return {"media_in":[w/72,h/72],"vector_span_mm_min_max":[min(millimeters),max(millimeters)],
            "count":len(gaps),"raster_dpi":144,"pixel_span_min_max":[min(px),max(px)],
            "other_pdf_features_not_scored":data["unsupported"]}


def validate(readback,pdfs):
    paths=[readback,*pdfs]
    def hashes():
        return {p.name:sha256(p.read_bytes()).hexdigest() for p in paths}
    before=hashes()
    require(len(before)==len(paths),"use unique file names")
    result=dict(model=model(readback),sheets={p.name:plotted(p) for p in pdfs},sha256=before)
    require(before==hashes(),"files changed during inspection")
    return result


if __name__=="__main__":
    import argparse
    a=argparse.ArgumentParser()
    a.add_argument("readback",type=Path)
    a.add_argument("pdf",nargs="+",type=Path)
    a.add_argument("--report",type=Path,required=True)
    args=a.parse_args()
    evidence=validate(args.readback,args.pdf)
    with args.report.open("x",encoding="utf-8") as f:
        json.dump(evidence,f,indent=2)
    print(json.dumps({"drawing":evidence["model"],"sheets":evidence["sheets"]}))
