"""Offline DXF preview for trusted original examples. Not an AutoCAD plot.
Requires the optional resvg-py package. Coordinates come from the active layout.
"""
from pathlib import Path
import argparse
import ezdxf
from ezdxf.addons.drawing import Frontend, RenderContext, config, svg, layout
from ezdxf.math import BoundingBox2d


def preview(path,output,width=2400,keep_svg=False):
    from resvg_py import svg_to_bytes
    if output.suffix.lower()!=".png" or output.exists():
        raise ValueError("Choose a new PNG")
    doc=ezdxf.readfile(path)
    sheet=doc.layouts.active_layout()
    if doc.header["$TILEMODE"] or sheet.dxf.plot_paper_units not in (0,1):
        raise ValueError("Specify a drawing with an active paper-space layout")
    w,h=sheet.dxf.paper_width,sheet.dxf.paper_height
    mm=1. if sheet.dxf.plot_paper_units==1 else 25.4
    if not (1<=w<=3000 and 1<=h<=3000 and 320<=width<=8000 and width*h/w<=8000):
        raise ValueError("Unexpected media or raster dimensions")
    backend=svg.SVGBackend()
    opt=config.Configuration(background_policy=config.BackgroundPolicy.WHITE,color_policy=config.ColorPolicy.COLOR)
    Frontend(RenderContext(doc),backend,config=opt).draw_layout(sheet)
    data=backend.get_string(layout.Page(w,h),settings=layout.Settings(fit_page=False,scale=mm),
                            render_box=BoundingBox2d([(0,0),(w/mm,h/mm)]))
    if keep_svg:
        with output.with_suffix(".svg").open("x",encoding="utf8") as f:f.write(data)
    pixels=svg_to_bytes(svg_string=data,dpi=96,width=width,skip_system_fonts=True,background="white")
    with output.open("xb") as f:f.write(pixels)
    return {"source":"ezdxf / resvg","width":width,"media_mm":[w,h],"layout":sheet.name,
            "native_plot":False,"input":path.name,"output":output.name}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("input",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--width",type=int,default=2400)
    parser.add_argument("--svg",action="store_true")
    args=parser.parse_args()
    print(preview(args.input,args.output,args.width,args.svg))
