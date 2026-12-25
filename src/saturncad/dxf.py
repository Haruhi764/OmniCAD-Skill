"""Editable 2D drafting and QA using portable DXF entities."""
from collections import Counter
from pathlib import Path
import math

import ezdxf
from ezdxf import bbox, disassemble
from ezdxf.math import BoundingBox2d, Vec2

from .dxf_io import write_preserving_mtext
from . import print_contract
from .leader_tokens import generated_color_errors
from .manifest import validate
from . import annotations, dimensions, omnigb, primitives, units

# Legacy files keep their original XDATA and table names. Never rewrite the source.
LEGACY_APPID = "OMNICAD"
APPID="SATURNCAD"
LAYOUT="SATURNCAD_SHEET"
VIEW_LAYER="_SATURNCAD_VIEWPORT"
FONT_STYLE="SATURNCAD_TEXT"
TYPE_NAMES={"line":"LINE", "circle":"CIRCLE", "arc":"ARC", "polyline":"LWPOLYLINE",
            "text":"TEXT"} | dict.fromkeys(omnigb.DIMENSIONS, "DIMENSION") | annotations.TYPES | primitives.TYPES

# Physical lengths in mm at paper scale, independent of the model unit.
DIMENSION_LENGTHS = dimensions.BASE_LENGTHS
NON_MM_DIMENSION_LENGTHS = dimensions.EXTRA_LENGTHS


def plotsize(sheet):
    width,height=sheet["size_mm"]
    left,edge=sheet.get("left_margin",25),sheet.get("edge_margin",10)
    return left,edge,width-edge,height-edge


def sheet_geometry(sheet):
    left,bottom,right,top=plotsize(sheet)
    usable=right-left,top-bottom
    below = 49 if sheet.get("include_title_block",True) else 7
    view_width,view_height=usable[0]-14,usable[1]-below-7
    return (left+usable[0]/2,bottom+below+view_height/2),(view_width,view_height)


def rectangle(space, corners, layer):
    x,y,a,b=corners
    return space.add_lwpolyline([(x,y),(a,y),(a,b),(x,b)],close=True,dxfattribs={"layer":layer})


def build(job):
    validate(job)
    d=ezdxf.new("R2018")
    d.header["$LASTSAVEDBY"] = ""
    d.units=units.INSUNITS[job["units"]]
    d.header["$PSLTSCALE"]=0
    d.header["$MEASUREMENT"]=units.measurement(job)
    d.appids.new(APPID)
    d.styles.new(FONT_STYLE,dxfattribs={"font":job.get("font","Arial.ttf")})
    for name,pattern in (("CENTER",[30,18,-4,4,-4]),("DASHED",[18,12,-6])):
        d.linetypes.new(name,dxfattribs={"pattern":[part/units.MM[job["units"]] for part in pattern]})
    for name,attrs in job["layers"].items():
        d.layers.new(name,dxfattribs={"color":attrs.get("color",7),
                                     "lineweight":attrs.get("weight",25),
                                     "linetype":attrs.get("linetype","CONTINUOUS").upper()})
    m=d.modelspace()
    for spec in job["entities"]:
        a={"layer":spec["layer"]}
        kind=spec["type"]
        if kind in annotations.TYPES:
            entity=annotations.draw(m,spec,a,units.viewport_scale(job),unit_mm=units.MM[job["units"]])
        elif kind in primitives.TYPES:
            entity=primitives.draw(m,spec,a,unit_mm=units.MM[job["units"]],text_style=FONT_STYLE,
                                   paper_scale=units.viewport_scale(job))
        elif kind=="line":
            entity=m.add_line(spec["start"],spec["end"],dxfattribs=a)
        elif kind=="circle":
            entity=m.add_circle(spec["center"],spec["radius"],dxfattribs=a)
        elif kind=="arc":
            entity=m.add_arc(spec["center"],spec["radius"],spec["start_angle"],spec["end_angle"],dxfattribs=a)
        elif kind=="polyline":
            points = [primitives.polyline_vertex(p,spec["id"]) for p in spec["points"]]
            entity=m.add_lwpolyline(points,format="xyb",close=spec.get("closed",False),dxfattribs=a)
        elif kind=="text":
            entity=m.add_text(spec["text"],dxfattribs=a|{"height":spec["height"],"insert":spec["insert"],"style":FONT_STYLE})
            if job["version"] == 2:
                entity.dxf.rotation = spec.get("rotation",0)
                entity.dxf.oblique = spec.get("oblique",0)
                entity.set_placement(spec["insert"], align=primitives.ALIGN[spec.get("align","LEFT")])
        else:
            entity=dimensions.draw(m,spec,a,job,FONT_STYLE)
        entity.set_xdata(APPID,[(1000,spec["id"])])
    if sheet:=job.get("sheet"):
        layout=d.layouts.new(LAYOUT)
        mm = units.paper_mm_per_unit(sheet)
        paper = lambda p: tuple(n/mm for n in p)
        layout.page_setup(size=paper(sheet["size_mm"]),margins=(0,0,0,0),
                          units="inch" if mm != 1 else "mm",device="DWG To PDF.pc3")
        d.layers.new("_SATURNCAD_FRAME",dxfattribs={"color":7,"lineweight":35})
        d.layers.new(VIEW_LAYER,dxfattribs={"plot":0})
        d.layers.get(VIEW_LAYER).off()
        left,bottom,right,top=plotsize(sheet)
        if sheet.get("include_frame",True):
            rectangle(layout,paper((left,bottom,right,top)),"_SATURNCAD_FRAME")
        if sheet.get("include_title_block",True):
            rectangle(layout,paper((right-160,bottom,right,bottom+38)),"_SATURNCAD_FRAME")
            layout.add_line(paper((right-160,bottom+15)),paper((right,bottom+15)),dxfattribs={"layer":"_SATURNCAD_FRAME"})
            for s,y,h in [(job["title"],bottom+24,4), (f'{job["drawing_id"]}   1:{sheet["scale_denominator"]:g}',bottom+6,3)]:
                layout.add_text(s,dxfattribs={"insert":paper((right-155,y)),"height":h/mm,"style":FONT_STYLE,"layer":"_SATURNCAD_FRAME"})
        center,size=sheet_geometry(sheet)
        layout.add_viewport(center=paper(center),size=paper(size),view_center_point=sheet["view_center"],
                            view_height=size[1]*units.viewport_scale(job),
                            dxfattribs={"layer":VIEW_LAYER,"flags":16384})
        d.layouts.set_active_layout(LAYOUT)
        d.header["$TILEMODE"]=0
    return d


def save_new(doc,path):
    # Exclusive create preserves existing DWGs, seeds and pending revisions.
    with Path(path).open("x",encoding="utf-8",newline="") as stream:
        write_preserving_mtext(doc,stream)


def drawing_app(doc):
    if doc is not None and LEGACY_APPID in doc.appids:
        if APPID in doc.appids:
            raise ValueError("Mixed drawing ID namespaces")
        return LEGACY_APPID
    return APPID


def indexed(space):
    ids={}
    app = drawing_app(space.doc)
    for e in space:
        if not e.has_xdata(app):
            continue
        tags=e.get_xdata(app)
        if len(tags)!=1 or tags[0].code!=1000 or tags[0].value in ids:
            raise ValueError("Malformed or duplicate SATURNCAD entity ID")
        ids[tags[0].value]=e
    return ids


def _unscaled_text(e):
    return not e.dxf.text_generation_flag and math.isclose(e.dxf.width,1.,rel_tol=1e-10)


def compare(spec, entity, tol, *, dimfactor=1., unit_mm=1., paper_scale=1., job=None):
    text_style = drawing_app(entity.doc) + "_TEXT"
    def close(actual, expected):
        if isinstance(expected,(list,tuple)):
            values = tuple(actual)
            target = (*expected, *(0. for _ in values[len(expected):]))
            return math.dist(values,target)<=tol
        return abs(actual-expected)<=tol

    if entity.dxftype()!=TYPE_NAMES[spec["type"]] or entity.dxf.layer.casefold()!=spec["layer"].casefold():
        return ["type or layer"]
    if not print_contract.by_layer(entity):
        return ["ByLayer properties"]
    # A WCS normal is dimensionless. A model-space distance tolerance cannot
    # authorize a tilted drawing plane, especially in non-mm jobs.
    if entity.dxf.hasattr("extrusion") and not math.dist(entity.dxf.extrusion,(0.,0.,1.))<=1e-10:
        return ["non-planar extrusion"]
    if entity.dxf.hasattr("thickness") and not abs(entity.dxf.thickness)<=tol:
        return ["out-of-plane thickness"]
    if spec["type"] == "polyline":
        if abs(entity.dxf.elevation)>tol:
            return ["polyline elevation"]
        if entity.has_width:
            return ["unexpected polyline width"]
    kind=spec["type"]
    if kind=="line":
        return [attr for attr in ("start","end")
                if not math.dist(entity.dxf.get(attr),(*spec[attr],0.))<=tol]
    if kind in annotations.TYPES:
        return annotations.compare(spec, entity, close, unit_mm=unit_mm)
    if kind in primitives.TYPES:
        issues = primitives.compare(spec, entity, close, unit_mm=unit_mm, text_style=text_style,
                                    paper_scale=paper_scale)
        if kind == "mleader":
            issues.extend(generated_color_errors(entity))
        return issues
    if kind in dimensions.NEW or (kind == "linear_dimension" and job and
                                  ("drafting" in job or {"dimlunit","dimdec"} & spec.keys())):
        bad=dimensions.geometry_errors(spec,entity,tol)
        if job:
            bad.extend(dimensions.style_errors(spec,entity,job))
        if (entity.override().get("dimpost") or "") != dimensions.display_template(spec):
            bad.append("dimension prefix or fit")
        return bad
    attrs={"linear_dimension":[("defpoint2","start"),("defpoint3","end")],
           "circle":[("center","center"),("radius","radius")],
           "arc":[("center","center"),("radius","radius")],
           "text":[("height","height")]}.get(kind,[])
    bad=[key for attr,key in attrs if not close(entity.dxf.get(attr),spec[key])]
    if kind=="text":
        align, position, _ = entity.get_placement()
        if (entity.dxf.text!=spec["text"] or entity.dxf.style!=text_style or not close(position,spec["insert"])
                or not _unscaled_text(entity) or align!=primitives.ALIGN[spec.get("align","LEFT")]
                or abs((entity.dxf.rotation-spec.get("rotation",0)+180)%360-180)>1e-6
                or abs(entity.dxf.oblique-spec.get("oblique",0))>1e-6):
            bad.append("text, position or style")
    if kind=="arc":
        for att in ("start_angle","end_angle"):
            if abs((entity.dxf.get(att)-spec[att]+180)%360-180)>1e-6:
                bad.append(att)
    if kind=="polyline":
        points=list(entity.get_points("xyb"))
        if entity.closed!=spec.get("closed",False) or len(points)!=len(spec["points"]) or any(
                not close(p[:2],expected[:2]) or abs(p[2]-(expected[2] if len(expected)==3 else 0))>1e-9
                for p,expected in zip(points,spec["points"])):
            bad.append("polyline points, bulges or closure")
    if kind=="linear_dimension":
        normal=Vec2.from_deg_angle(spec.get("angle",0)).orthogonal()
        if abs((Vec2(entity.dxf.defpoint)-Vec2(spec["base"])).dot(normal))>tol:
            bad.append("dimension line placement")
        if entity.dimtype!=0:
            return ["native dimension type"]
        cache = dimensions.cache_evidence(entity, tol)
        if cache is None or not cache["matches"]:
            bad.append("dimension display cache")
        if not close(entity.get_measurement(),spec["expected"]) or entity.dxf.text not in ("","<>"):
            bad.append("dimension measurement or override")
        style=entity.override()
        if job:
            bad.extend(dimensions.style_errors(spec,entity,job))
        if (style.get("dimpost") or "") != dimensions.display_template(spec):
            bad.append("dimension prefix or fit")
        if not math.isclose(style.get("dimlfac", 1), dimfactor, rel_tol=1e-12):
            bad.append("dimension display scale")
        if unit_mm!=1. and any(not math.isclose(style.get(key),value*paper_scale,rel_tol=1e-9)
                              for key,value in (DIMENSION_LENGTHS|NON_MM_DIMENSION_LENGTHS).items()):
            bad.append("dimension graphical lengths")
        if abs((entity.dxf.angle-spec.get("angle",0)+180)%360-180)>1e-6:
            bad.append("dimension angle")
    return bad


def duplicates(entities):
    # Full geometric signatures for common primitives; intentionally ignores layer.
    keys={}
    matches=[]
    for key,e in entities.items():
        if e.dxftype()=="LINE":
            signature=("LINE",*sorted((tuple(e.dxf.start),tuple(e.dxf.end))))
        elif e.dxftype()=="CIRCLE":
            signature=("CIRCLE",tuple(e.dxf.center),e.dxf.radius)
        else:
            continue
        if signature in keys:
            matches.append([keys[signature],key])
        keys[signature]=key
    return matches


def text_outline(entity):
    """Use ezdxf's placed text quadrilateral, including width and alignment."""
    outline = disassemble.make_primitive(entity).path
    if outline and len(outline) == 4:
        polygon = tuple(map(Vec2,outline.control_vertices()[:-1]))
        if len(polygon) == 4:
            return polygon
    return ()


def outlines_overlap(first, second, tol):
    """Separating-axis test on the projected quadrilaterals."""
    for polygon in (first,second):
        for a,b in zip(polygon, polygon[1:] + polygon[:1]):
            edge = b-a
            if edge.magnitude <= tol:
                continue
            axis = edge.orthogonal().normalize()
            left = [(p-a).dot(axis) for p in first]
            right = [(p-a).dot(axis) for p in second]
            if min(max(left),max(right))-max(min(left),min(right)) <= tol:
                return False
    return True


def text_collisions(entities,tol):
    ext = []
    for key, entity in entities.items():
        if entity.dxftype() == "TEXT":
            outline = text_outline(entity)
            if outline:
                ext.append((key, BoundingBox2d(outline), outline))
    if len(ext)<2:
        return []
    from .spatial import candidate_pairs
    boxes = [(*box.extmin,*box.extmax) for _,box,_ in ext]
    overlaps = []
    for left, right in candidate_pairs(boxes,tol):
        if outlines_overlap(ext[left][2],ext[right][2],tol):
            overlaps.append((min(left,right),max(left,right)))
    return [[ext[i][0], ext[j][0]] for i, j in sorted(overlaps)]


def _rectangle_matches(frame,corners,mm,tol):
    """Closed, straight, zero-width perimeter. Allow arbitrary start and winding."""
    points = list(frame.get_points("xy"))
    if len(points)!=4 or not frame.closed or frame.has_arc or frame.has_width:
        return False
    return any(all((Vec2(p)*mm).distance(Vec2(corners[(i+direction*j)%4])) <= tol
                   for j,p in enumerate(points))
               for i in range(4) for direction in (-1,1))


def check_sheet(doc, job):
    prefix = drawing_app(doc)
    layout_name = prefix + "_SHEET"
    view_layer = "_" + prefix + "_VIEWPORT"
    frame_layer = "_" + prefix.casefold() + "_frame"
    text_style = prefix + "_TEXT"
    sheet=job.get("sheet")
    if not sheet:
        return []
    if layout_name not in doc.layout_names():
        return ["missing layout"]
    p=doc.layouts.get(layout_name)
    frame=[e for e in p.query("LWPOLYLINE") if e.dxf.layer.casefold()==frame_layer]
    mm = units.paper_mm_per_unit(sheet)
    tol_paper = job.get("tolerance_mm",.01)
    result=[]
    if (p.dxf.plot_paper_units != (0 if mm != 1 else 1)
            or any(abs(a-b)>tol_paper for a,b in zip((p.dxf.paper_width,p.dxf.paper_height),sheet["size_mm"]))):
        result.append("paper units or physical media size")
    frame_enabled = sheet.get("include_frame",True)
    if len(frame) != int(frame_enabled)+int(sheet.get("include_title_block",True)):
        result.append("missing or unexpected sheet decoration")
    if frame_enabled:
        l,b,r,t=plotsize(sheet)
        corners = [(l,b),(r,b),(r,t),(l,t)]
        if not any(_rectangle_matches(e,corners,mm,tol_paper) for e in frame):
            result.append("frame margins")
    l,b,r,t=plotsize(sheet)
    expected_title=sheet.get("include_title_block",True)
    if expected_title:
        title=[(r-160,b),(r,b),(r,b+38),(r-160,b+38)]
        if not any(_rectangle_matches(e,title,mm,tol_paper) for e in frame):
            result.append("title frame")
    drawn=[e for e in p if e.dxftype()!="VIEWPORT"]
    if (len(drawn)!=len(frame)+3*int(expected_title)
            or any(e.dxf.layer.casefold()!=frame_layer or not print_contract.decoration(e,tol_paper/mm) for e in drawn)):
        result.append("unexpected or hidden paper entities")
    if expected_title:
        texts=sorted(p.query("TEXT"), key=lambda e:e.dxf.insert.y)
        targets=[(f'{job["drawing_id"]}   1:{sheet["scale_denominator"]:g}',b+6,3),(job["title"],b+24,4)]
        if len(texts)!=2 or any(e.dxf.text!=s or e.dxf.style!=text_style
                                or abs(e.dxf.height*mm-h)>tol_paper
                                or (Vec2(e.dxf.insert)*mm).distance(Vec2(r-155,y))>tol_paper
                                or not _unscaled_text(e) or e.dxf.halign or e.dxf.valign or abs(e.dxf.oblique)>1e-6
                                or abs(e.dxf.rotation)>1e-6 for e,(s,y,h) in zip(texts,targets)):
            result.append("title text or placement")
        dividers=list(p.query("LINE"))
        if (len(dividers)!=1 or not any(
                max((Vec2(u)*mm).distance(Vec2(r-160,b+15)),(Vec2(v)*mm).distance(Vec2(r,b+15)))<=tol_paper
                for u,v in ((dividers[0].dxf.start,dividers[0].dxf.end),(dividers[0].dxf.end,dividers[0].dxf.start)))):
            result.append("title separator")
    if (any(e.dxf.id!=1 and e.dxf.layer!=view_layer for e in p.query("VIEWPORT"))
            or p.dxf.plot_type!=5 or p.dxf.plot_rotation!=0
            or abs(p.dxf.plot_origin_x_offset)>tol_paper or abs(p.dxf.plot_origin_y_offset)>tol_paper
            or p.dxf.scale_numerator<=0 or p.dxf.scale_denominator<=0
            or not math.isclose(p.dxf.scale_numerator,p.dxf.scale_denominator,rel_tol=1e-10)):
        result.append("unexpected viewport or plot setup")
    views=[e for e in p.query("VIEWPORT") if e.dxf.layer==view_layer]
    if len(views)!=1:
        return result+["missing or duplicate model viewport"]
    v=views[0]
    center,size=sheet_geometry(sheet)
    checks=(math.dist(Vec2(v.dxf.center)*mm,center),
            math.dist((v.dxf.width*mm,v.dxf.height*mm),size),
            math.dist(tuple(v.dxf.view_center_point)[:2],sheet["view_center"]),
            abs(v.dxf.view_height-v.dxf.height*mm*units.viewport_scale(job)))
    tol=units.model_tolerance(job)
    if (max(checks[:2])>tol_paper or max(checks[2:])>tol
            or view_layer not in doc.layers or doc.layers.get(view_layer).dxf.plot
            or v.dxf.status<=0 or not v.dxf.flags&16384 or v.dxf.flags&print_contract.UNSUPPORTED_VIEW
            or abs(v.dxf.view_twist_angle)>1e-8 or v.dxf.view_target_point.magnitude>tol
            or math.dist(v.dxf.view_direction_vector,(0,0,1))>1e-9
            or {name.casefold() for name in v.frozen_layers} & {name.casefold() for name in job["layers"]}):
        result.append("model viewport position, scale, or print setting")
    result.extend(f"viewport appearance override: {name}"
                  for name in print_contract.viewport_overrides(doc,job["layers"],v.dxf.handle))
    cx,cy=sheet["view_center"]
    w,h=(x*units.viewport_scale(job)/2 for x in size)
    if not _in_view(doc.modelspace(),cx-w-tol,cy-h-tol,cx+w+tol,cy+h+tol):
        result.append("geometry outside viewport")
    return result


def _in_view(space,left,bottom,right,top):
    """Endpoints and circle extrema are exact. Delegate other geometry to ezdxf."""
    remaining = []
    for e in space:
        if e.dxftype()=="LINE":
            for p in (e.dxf.start,e.dxf.end):
                if not (left<=p.x<=right and bottom<=p.y<=top):
                    return False
        elif e.dxftype()=="CIRCLE" and e.dxf.extrusion==(0,0,1):
            p,r=e.dxf.center,e.dxf.radius
            if not (left<=p.x-r<=p.x+r<=right and bottom<=p.y-r<=p.y+r<=top):
                return False
        else:
            remaining.append(e)
    if not remaining:
        return True
    box=bbox.extents(remaining)
    return (not box.has_data or
            left<=box.extmin.x<=box.extmax.x<=right and bottom<=box.extmin.y<=box.extmax.y<=top)


def audit(doc,job):
    from .formal import internal_notes

    validate(job)
    prefix = drawing_app(doc)
    text_style = prefix + "_TEXT"
    frame_layer = "_" + prefix + "_FRAME"
    tol=units.model_tolerance(job)
    m=doc.modelspace()
    check=doc.audit()
    ids=indexed(m)
    issues={}
    factor,mm,scale=units.dimension_factor(job),units.MM[job["units"]],units.viewport_scale(job)
    for spec in job["entities"]:
        key=spec["id"]
        bad=compare(spec,ids[key],tol,dimfactor=factor,
                    unit_mm=mm,paper_scale=scale,job=job) if key in ids else ["missing"]
        if bad:
            issues[key]=bad
    layer_errors=[]
    used_patterns = set()
    for name,a in job["layers"].items():
        if name not in doc.layers:
            layer_errors.append(name)
            continue
        layer=doc.layers.get(name)
        got=layer.dxf
        used_patterns.add(a.get("linetype","CONTINUOUS").upper())
        if (layer.transparency or not got.plot or got.flags&5 or got.hasattr("true_color") or
                (got.color,got.lineweight,got.linetype.upper())!=(a.get("color",7),a.get("weight",25),a.get("linetype","CONTINUOUS").upper())):
            layer_errors.append(name)
    if "sheet" in job:
        used_patterns.add("CONTINUOUS")
        frame=doc.layers.get(frame_layer) if frame_layer in doc.layers else None
        if (frame is None or not frame.dxf.plot or frame.dxf.flags&5 or frame.dxf.color!=7
                or frame.rgb is not None or frame.transparency or frame.dxf.lineweight!=35
                or frame.dxf.linetype.upper()!="CONTINUOUS"):
            layer_errors.append(frame_layer)
    changed=[name for name in sorted(used_patterns) if not print_contract.matches_pattern(doc,name,mm)]
    if changed:
        issues["$pattern"]=changed
    if text_style not in doc.styles or doc.styles.get(text_style).dxf.font.casefold()!=job.get("font","Arial.ttf").casefold():
        issues.setdefault("$text_style",[]).append("font substitution")
    else:
        style=doc.styles.get(text_style).dxf
        if (style.generation_flags or not math.isclose(style.width,1.,rel_tol=1e-10)
                or abs(style.oblique)>1e-8 or style.height or style.bigfont):
            issues.setdefault("$text_style",[]).append("changed glyph transform or alternate font")
    if doc.header.get("$PSLTSCALE",1)!=0 or not math.isclose(doc.header.get("$LTSCALE",1.),1.,rel_tol=1e-10):
        issues.setdefault("$linetype_scale",[]).append("changed model or viewport pattern scale")
    expected={entity["id"] for entity in job["entities"]}
    unit_check = {"units_mm":doc.units==4,
                  "measurement_match":doc.header.get("$MEASUREMENT")==units.measurement(job),
                  "measurement":doc.header.get("$MEASUREMENT")}
    if job["version"] == 2:
        unit_check.update(units_match=doc.units==units.INSUNITS[job["units"]], model_units=job["units"])
    result = {**unit_check,"entity_errors":issues,"unexpected_ids":sorted(set(ids)-expected),
            "untagged_model_entities":len(m)-len(ids),"layers_bad":layer_errors,"sheet_errors":check_sheet(doc,job),
            "duplicates":duplicates(ids), "possible_text_overlaps":text_collisions(ids,tol),
            "audit_errors":len(check.errors),"audit_fixes":len(check.fixes),"internal_notes":internal_notes(doc),
            "entity_types":dict(Counter(e.dxftype() for e in m))}
    normalized=[e["id"] for e in job["entities"] if e.get("dimlunit")=="architectural"
                and dimensions.display_template(e)!=e.get("display","")]
    if normalized:
        result["architectural_unit_mark_normalized"]=normalized
    if "drafting" in job:
        from .draft_audit import inspect
        result["drafting"] = inspect(doc,job,ids)
    return result
