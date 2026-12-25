"""Original 1:12, inch-model / ANSI B drawing for native round-trip probes.

An independent reconstruction of a workload shape, not a user's source file.
"""
import argparse
from pathlib import Path


def inspection_panel():
    entities=[]
    def add(kind,key,level="PROFILE",**kwargs):
        entities.append(dict(id=key,layer=level,type=kind,source="dimensioned panel layout",**kwargs))
    def text(key,x,y,string,height=1.25):
        add("text",key,"NOTES",insert=[x,y],text=string,height=height)
    def line(key,a,b,layer="DETAIL"):
        add("line",key,layer,start=a,end=b)
    def loop(x,y,w,h):
        return [[x,y],[x+w,y],[x+w,y+h],[x,y+h]]
    def dim(key,a,b,base,theta=0):
        add("linear_dimension",key,"MEASURE",start=a,end=b,angle=theta,base=base,
            expected=abs(b[theta//90]-a[theta//90]),dimlunit="architectural",dimdec=3)

    text("no",0,105,"I-01",2.8)
    text("title",13,105,"DISTRIBUTION PANEL   /   PORT SCHEDULE",2.35)
    text("view",125,105,"FRONT ELEVATION     1 : 12     ANSI B",1.6)
    line("title-rule",[0,102],[180,102],"PROFILE")
    add("polyline","face",points=loop(27,19,126,72),closed=True)
    add("polyline","reveal","DETAIL",points=loop(28,20,124,70),closed=True)
    for j,x in enumerate((27,152)):
        add("pattern_hatch","rib"+str(j),"DETAIL",pattern="ANSI31",rings=[loop(x,19,1,72)],scale=.9)
    for i in range(12):
        y=22+6*i
        for k in range(20):
            x=33+6*k
            add("circle",f"port{i:02d}-{k:02d}",center=[x,y],radius=1.4)
        for end,x,side,mid,label in (("IN",31.6,"right",24,10),("OUT",148.4,"left",156,162)):
            leaders=[{"side":side,"points":[[x,y],[mid,y]]}]
            if i%3==0:
                leaders=[{"side":side,"points":[[x+(.41 if end=="IN" else -.41),y+s*.99],
                                [mid,y+s*1.33]]} for s in (-1,1)]
            add("mleader",f"bank{end}{i:02d}","NOTES",insert=[label,y],
                text=f"{end} {i+1:02d}",height=1.3,arrow_size=.95,
                leaders=leaders,leader_type="straight" if i%2==0 else "spline")
        if i!=11:
            line(f"rail{i:02d}",[28,y+3],[152,y+3])
    for i in range(20):
        x=33+i*6
        for n,y in enumerate((19,91)):
            line(f"tick{i:02d}-{n}",[x,y-.55],[x,y+.55])
        text(f"index{i:02d}",x-.93,93.5,f"{i+1:02d}",1.06)
    dim("face-width",[27,19],[153,19],[27,14])
    dim("face-height",[153,19],[153,91],[177,19],90)
    line("footer",[0,9],[180,9],"PROFILE")
    add("mtext","summary","NOTES",insert=[0,7],height=1.3,width=62,
        text=r"12 BANKS  /  20 PORTS EACH\P240 PORTS   |   6 IN. PITCH")
    add("ellipse","legend-oblong","PROFILE",center=[73,5],major_axis=[3,0],ratio=.45)
    text("legend-port",79,4.4,"SLOT")
    add("arc","legend-arc",center=[97,4.5],radius=2,start_angle=0,end_angle=180)
    text("legend-crown",102,4.4,"CROWN")
    add("spline","legend-flex","PROFILE",points=[[122,5],[124,6],[127,4],[129,5]])
    text("legend-link",132,4.4,"FLEXIBLE LINK")
    text("unit",162,4.4,"UNITS   IN.",1.45)
    return dict(version=2,units="in",display_units="in",drawing_id="I-01",title="Distribution panel",
                font="Arial.ttf",layers={"PROFILE":{"weight":35},"NOTES":{"weight":18},
                                        "DETAIL":{"weight":13},"MEASURE":{"weight":18}},
                entities=entities,required_formats=["dxf","dwg","pdf"],
                sheet=dict(size_mm=[431.8,279.4],paper_units="in",include_title_block=False,
                           left_margin=10,edge_margin=10,view_center=[90,55],scale_denominator=12),
                requirements=[dict(id="ports",scope="required",source="panel envelope and schedule",
                                   entities=[e["id"] for e in entities],
                                   statement="240 ports and 24 native bank leaders, preserve printed schedule",visual=True)])


if __name__=="__main__":
    from saturncad import dxf, records
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    folder=parser.parse_args().folder
    folder.mkdir(exist_ok=False)
    job=inspection_panel()
    drawing=dxf.build(job)
    records.write_json(folder/"I-01.json",job)
    dxf.save_new(drawing,folder/"I-01.dxf")
