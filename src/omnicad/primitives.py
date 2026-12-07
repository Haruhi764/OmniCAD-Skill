"""Manifest v2 editable CAD entities with geometry readback."""
import math
from itertools import combinations

from ezdxf.enums import TextEntityAlignment
from ezdxf.lldxf.const import HATCH_STYLE_NESTED
from ezdxf.math import Vec2, bulge_to_arc, intersection_line_line_2d, is_point_in_polygon_2d, is_point_on_line_2d
from ezdxf.render import ConnectionSide, TextAlignment
from ezdxf.tools import pattern

from .manifest import InvalidJob, nonempty, number, point, polyline_vertex

TYPES = {"ellipse":"ELLIPSE", "spline":"SPLINE", "leader":"LEADER", "pattern_hatch":"HATCH",
         "mleader":"MULTILEADER", "mtext":"MTEXT"}
LEADER_TYPES = {"straight": 1, "spline": 2}
MTEXT_ATTACHMENTS = {"top_left": 1, "top_center": 2, "top_right": 3,
                     "middle_left": 4, "middle_center": 5, "middle_right": 6,
                     "bottom_left": 7, "bottom_center": 8, "bottom_right": 9}
ALIGN = {k: TextEntityAlignment[k] for k in ("LEFT","CENTER","RIGHT","MIDDLE_CENTER")}
PATTERNS = set(pattern.load()) | {"SOLID"}


def doubled_area(vertices):
    """Shoelace area plus each signed circular segment's area."""
    origin = Vec2(vertices[0][:2])
    area = 0.
    for first,second in zip(vertices,vertices[1:]+vertices[:1]):
        a,b = Vec2(first[:2])-origin,Vec2(second[:2])-origin
        bulge = first[2]
        area += a.det(b)
        if abs(bulge) < 1e-4:
            chord = b-a
            area += chord.dot(chord)*(2/3)*bulge
        else:
            angle = 4*math.atan(bulge)
            radius = a.distance(b)*(abs(bulge)+1/abs(bulge))/4
            area += radius**2*(angle-math.sin(angle))
    return area


def hatch_polygon(vertices, tolerance):
    """Approximate topology for validation only; emitted bulges remain native."""
    points = []
    for first, second in zip(vertices, vertices[1:] + vertices[:1]):
        a, b = Vec2(first[:2]), Vec2(second[:2])
        points.append(a)
        bulge = first[2]
        if not bulge or abs(bulge)*a.distance(b)/2 <= tolerance/8:
            continue
        center, _, _, radius = bulge_to_arc(a,b,bulge)
        sweep = 4*math.atan(bulge)
        # Stable even when the sagitta is tiny relative to the radius.
        angle_step = 4*math.asin(math.sqrt(min(.5,tolerance/(16*radius))))
        if not angle_step or abs(sweep) > 2048*angle_step:
            raise InvalidJob("Hatch boundary exceeds topology sampling budget at this tolerance")
        count = max(2,math.ceil(abs(sweep)/angle_step))
        angle = (a-center).angle
        points.extend(center+Vec2.from_angle(angle+sweep*i/count,radius) for i in range(1,count))
    return points


def intersect(a,b,tolerance):
    if any(min(p[k] for p in a)-tolerance > max(p[k] for p in b)
           or min(p[k] for p in b)-tolerance > max(p[k] for p in a) for k in (0,1)):
        return False
    return (intersection_line_line_2d(a,b,virtual=False,abs_tol=tolerance) is not None
            or any(is_point_on_line_2d(p,*b,ray=False,abs_tol=tolerance) for p in a)
            or any(is_point_on_line_2d(p,*a,ray=False,abs_tol=tolerance) for p in b))


def validate_text(spec):
    number(spec.get("rotation", 0), "text.rotation")
    if abs(number(spec.get("oblique", 0), "text.oblique")) > 85:
        raise InvalidJob("Text oblique angle must be within ±85°")
    if spec.get("align", "LEFT") not in ALIGN:
        raise InvalidJob("Unsupported TEXT alignment")


# Accept up to half of an 8-decimal serialization step above 2π.
ELLIPSE_END_ROUNDING = 5e-9


def ellipse_end(spec):
    return min(spec.get("end_param",math.tau),math.tau)


def validate(spec, tolerance):
    kind = spec["type"]
    if kind == "ellipse":
        point(spec["center"], "ellipse.center")
        axis = point(spec["major_axis"], "ellipse.major_axis")
        ratio = number(spec["ratio"], "ellipse.ratio", 0)
        if math.hypot(*axis) * ratio <= tolerance or ratio > 1:
            raise InvalidJob("Ellipse axes must be positive, with minor <= major")
        start=number(spec.get("start_param",0),"ellipse.start_param")
        end=number(spec.get("end_param",math.tau),"ellipse.end_param")
        if not 0<=start<math.tau or not 0<end<=math.tau+ELLIPSE_END_ROUNDING or start==ellipse_end(spec):
            raise InvalidJob("Invalid ellipse parameters in radians")
    elif kind == "spline" and "control_points" in spec:
        pts=[point(p,"spline.control_points") for p in spec["control_points"]]
        degree=spec.get("degree",3)
        if ("points" in spec or type(degree) is not int or not 1<=degree<=3 or len(pts)<=degree or
                type(spec.get("closed",False)) is not bool):
            raise InvalidJob("Invalid explicit spline degree, vertices or closure")
        knots=[number(n,"spline.knots") for n in spec["knots"]]
        if (len(knots)!=len(pts)+degree+1 or knots!=sorted(knots) or knots[degree]>=knots[-degree-1]
                or (spec.get("closed") and math.dist(pts[0],pts[-1])>tolerance)):
            raise InvalidJob("Invalid spline knots or closed endpoints")
    elif kind in {"spline", "leader"}:
        coords = [point(p, kind) for p in spec["points"]]
        if (len(coords) < (4 if kind == "spline" else 2)
                or any(math.dist(a,b) <= tolerance for a,b in zip(coords,coords[1:]))):
            raise InvalidJob(f"Insufficient distinct {kind} vertices")
    elif kind == "mtext":
        allowed = {"id", "type", "layer", "source", "insert", "text", "height", "width",
                   "rotation", "attachment", "line_spacing_factor"}
        if unsupported := spec.keys() - allowed:
            raise InvalidJob(f"Unsupported MTEXT manifest fields: {', '.join(sorted(unsupported))}")
        point(spec["insert"], "mtext.insert")
        nonempty(spec["text"], "mtext.text (use \\P for line breaks)")
        number(spec["height"], "mtext.height", 0)
        number(spec["width"], "mtext.width", 0)
        number(spec.get("rotation",0), "mtext.rotation")
        spacing = number(spec.get("line_spacing_factor",1), "mtext.line_spacing_factor")
        if spec.get("attachment","top_left") not in MTEXT_ATTACHMENTS or not .25 <= spacing <= 4:
            raise InvalidJob("Invalid MTEXT attachment or line spacing")
    elif kind == "mleader":
        point(spec["insert"], "mleader.insert")
        if spec.get("leader_type","straight") not in LEADER_TYPES:
            raise InvalidJob("MLEADER type must be straight or spline")
        number(spec["height"], "mleader.height", 0)
        number(spec["arrow_size"], "mleader.arrow_size", 0)
        nonempty(spec["text"], "mleader.text (use \\P for line breaks)")
        if spec.get("align", "left") not in {"left", "center", "right"} or not spec["leaders"]:
            raise InvalidJob("MLEADER needs an alignment and at least one leader")
        for branch in spec["leaders"]:
            pts = [point(p,"mleader vertex") for p in branch["points"]]
            if branch["side"] not in {"left","right"} or not pts or any(
                    math.dist(a,b)<=tolerance for a,b in zip(pts,pts[1:])):
                raise InvalidJob("Invalid MLEADER branch")
    else:
        if nonempty(spec["pattern"], "pattern") not in PATTERNS:
            raise InvalidJob("Unknown built-in hatch pattern")
        number(spec.get("scale", 1), "hatch.scale", 0)
        angle = number(spec.get("angle", 0), "hatch.angle")
        if spec["pattern"]=="SOLID" and (angle or "scale" in spec):
            raise InvalidJob("A solid hatch has no angle or scale")
        rings = [[polyline_vertex(p, "hatch.ring") for p in ring] for ring in spec["rings"]]
        if not rings:
            raise InvalidJob("Hatch requires an exterior ring")
        for ring in rings:
            edges = list(zip(ring, ring[1:]+ring[:1]))
            if len(ring) < 3 or any(math.dist(a[:2],b[:2]) <= tolerance for a,b in edges):
                raise InvalidJob("Invalid hatch ring")
            try:
                area = doubled_area(ring)
            except OverflowError as exc:
                raise InvalidJob("Hatch ring area overflows") from exc
            if not math.isfinite(area) or abs(area) <= tolerance**2:
                raise InvalidJob("Invalid hatch ring")
        polygons = [hatch_polygon(ring,tolerance) for ring in rings]
        if sum(map(len,polygons)) > 4096:
            raise InvalidJob("Hatch boundary exceeds topology sampling budget")
        segments = [list(zip(ring,ring[1:]+ring[:1])) for ring in polygons]
        for sides in segments:
            for (i,a),(j,b) in combinations(enumerate(sides),2):
                if j-i not in (1,len(sides)-1) and intersect(a,b,tolerance):
                    raise InvalidJob("Hatch self-intersection")
        if any(is_point_in_polygon_2d(p,polygons[0],abs_tol=tolerance) != 1 for ring in polygons[1:] for p in ring):
            raise InvalidJob("Hatch islands must be inside the exterior")
        if any(intersect(a,b,tolerance) for x,y in combinations(segments,2) for a in x for b in y):
            raise InvalidJob("Hatch rings intersect or touch")
def draw(model, spec, attrs, *, unit_mm=1., text_style="Standard", paper_scale=1.):
    kind = spec["type"]
    if kind == "ellipse":
        return model.add_ellipse(spec["center"], spec["major_axis"], spec["ratio"],
                                 start_param=spec.get("start_param",0),end_param=ellipse_end(spec),
                                 dxfattribs=attrs)
    if kind == "spline":
        if "control_points" in spec:
            entity=model.add_spline(degree=spec.get("degree",3),dxfattribs=attrs)
            entity.control_points=spec["control_points"]
            entity.knots=spec["knots"]
            entity.closed=spec.get("closed",False)
            return entity
        return model.add_spline(fit_points=spec["points"], degree=3, dxfattribs=attrs)
    if kind == "leader":
        return model.add_leader(spec["points"], dimstyle="Standard",
                                override={"dimasz":1.8*paper_scale,"dimtxt":2.5*paper_scale},
                                dxfattribs=attrs)
    if kind == "mtext":
        return model.add_mtext(spec["text"], dxfattribs=attrs | {
            "insert":spec["insert"], "char_height":spec["height"], "width":spec["width"], "style":text_style,
            "rotation":spec.get("rotation",0), "attachment_point":MTEXT_ATTACHMENTS[spec.get("attachment","top_left")],
            "line_spacing_factor":spec.get("line_spacing_factor",1)})
    if kind == "mleader":
        builder = model.add_multileader_mtext(dxfattribs=attrs)
        if spec.get("leader_type") == "spline":
            builder.set_leader_properties(leader_type=LEADER_TYPES["spline"])
        builder.set_content(spec["text"], char_height=spec["height"], style=text_style,
                            alignment=TextAlignment[spec.get("align","left")])
        builder.set_arrow_properties(size=spec["arrow_size"])
        builder.set_connection_properties(landing_gap=spec["height"]/2, dogleg_length=spec["height"]*2)
        for branch in spec["leaders"]:
            builder.add_leader_line(ConnectionSide[branch["side"]], Vec2.list(branch["points"]))
        builder.build(Vec2(spec["insert"]))
        return builder.multileader
    hatch = model.add_hatch(dxfattribs=attrs)
    if spec["pattern"]=="SOLID":
        hatch.set_solid_fill(style=HATCH_STYLE_NESTED)
    else:
        hatch.set_pattern_fill(spec["pattern"], scale=spec.get("scale",1)/unit_mm,
                               angle=spec.get("angle",0), style=HATCH_STYLE_NESTED,
                               definition=pattern.load()[spec["pattern"]])
    hatch.dxf.color = 256
    for i, ring in enumerate(spec["rings"]):
        hatch.paths.add_polyline_path([polyline_vertex(p,"hatch.ring") for p in ring],
                                      is_closed=True, flags=1 if i == 0 else 0)
    return hatch


def compare(spec, entity, close, *, unit_mm=1., text_style="Standard", paper_scale=1.):
    def vertices(actual, expected):
        return len(actual) == len(expected) and all(close(p,q) for p,q in zip(actual,expected))

    kind = spec["type"]
    if kind == "ellipse":
        valid = (close(entity.dxf.center, spec["center"]) and close(entity.dxf.major_axis, spec["major_axis"])
                 and math.isclose(entity.dxf.ratio, spec["ratio"], abs_tol=1e-9)
                 and math.isclose(entity.dxf.start_param, spec.get("start_param",0), abs_tol=1e-9)
                 and math.isclose(entity.dxf.end_param, ellipse_end(spec), abs_tol=1e-9))
    elif kind == "spline":
        if "control_points" in spec:
            valid=(entity.dxf.degree==spec.get("degree",3) and entity.closed==spec.get("closed",False)
                   and vertices(entity.control_points,spec["control_points"]) and not len(entity.fit_points)
                   and len(entity.knots)==len(spec["knots"]) and all(
                       math.isclose(a,b,abs_tol=1e-9) for a,b in zip(entity.knots,spec["knots"]))
                   and all(math.isclose(w,1.) for w in entity.weights))
        else:
            valid = entity.dxf.degree==3 and not entity.closed and vertices(entity.fit_points,spec["points"])
    elif kind == "leader":
        valid = (entity.dxf.has_arrowhead==1 and vertices(entity.vertices,spec["points"]) and
                 math.isclose(entity.override().get("dimasz"),1.8*paper_scale,rel_tol=1e-9))
    elif kind == "mtext":
        valid = (entity.text == spec["text"] and entity.dxf.style == text_style
                 and close(entity.dxf.insert,spec["insert"]) and close(entity.dxf.width,spec["width"])
                 and close(entity.dxf.char_height,spec["height"])
                 and abs((entity.get_rotation()-spec.get("rotation",0)+180)%360-180) <= 1e-6
                 and entity.dxf.attachment_point == MTEXT_ATTACHMENTS[spec.get("attachment","top_left")]
                 and math.isclose(entity.dxf.line_spacing_factor,spec.get("line_spacing_factor",1),abs_tol=1e-9))
    elif kind == "mleader":
        ctx = entity.context
        actual = [(leader.dogleg_vector.x>0,line.vertices) for leader in ctx.leaders for line in leader.lines]
        pending = list(actual)
        for branch in spec["leaders"]:
            match = next((i for i,(left,pts) in enumerate(pending)
                          if left==(branch["side"]=="left") and vertices(pts,branch["points"])),None)
            if match is None:
                return ["mleader branch topology"]
            pending.pop(match)
        mtext=ctx.mtext
        style=entity.doc.entitydb.get(mtext.style_handle) if mtext else None
        valid = (not pending and mtext is not None and mtext.default_content==spec["text"]
                 and close(mtext.insert,spec["insert"]) and mtext.alignment==TextAlignment[spec.get("align","left")]
                 and style is not None and style.dxftype()=="STYLE" and style.dxf.name==text_style
                 and close(ctx.char_height,spec["height"]) and close(ctx.arrow_head_size,spec["arrow_size"])
                 and close(entity.dxf.arrow_head_size,spec["arrow_size"]) and entity.dxf.leader_type==LEADER_TYPES[spec.get("leader_type","straight")]
                 and entity.dxf.style_handle==entity.doc.mleader_styles.get("Standard").dxf.handle
                 and not entity.dxf.get("arrow_head_handle"))
    else:
        rings = list(entity.paths)
        solid=spec["pattern"]=="SOLID"
        valid = (entity.dxf.pattern_name == spec["pattern"] and bool(entity.dxf.solid_fill)==solid
                 and len(list(entity.paths.rendering_paths(entity.dxf.hatch_style))) == len(rings)
                 and (solid or (entity.dxf.pattern_double==0
                     and abs((entity.dxf.pattern_angle-spec.get("angle",0)+180)%360-180)<=1e-6
                     and math.isclose(entity.dxf.pattern_scale,spec.get("scale",1)/unit_mm,rel_tol=1e-9)))
                 and len(rings) == len(spec["rings"])
                 and all(getattr(ring, "is_closed", False)
                         and bool(ring.path_type_flags & 1) == (index == 0)
                         and len(ring.vertices)==len(pts)
                         and all(close(a[:2],b[:2]) and abs(a[2]-(b[2] if len(b)==3 else 0))<=1e-9
                                 for a,b in zip(ring.vertices,pts))
                         for index,(ring,pts) in enumerate(zip(rings,spec["rings"]))))
    return [] if valid else [f"{kind} geometry or attributes"]
