"""Plan local annotation edits against the geometry already in a manifest."""
from copy import deepcopy
from functools import lru_cache
import math

from ezdxf import bbox, path
from ezdxf.fonts import fonts
from ezdxf.math import Vec2

from . import dimensions, omnigb, units
from .formal import drawing_text
from .regions import Boundary, HatchRegion, curved
from .planning import FixedInk, Option, solve


TEXT_TYPES = {"TEXT", "MTEXT", "ATTRIB"}
OUTLINES = {"LINE", "LWPOLYLINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE", "HATCH"}


@lru_cache(maxsize=32)
def _font_chars(name):
    manager = fonts.font_manager
    if not manager.has_font(name):
        return None
    try:
        face = manager.get_ttf_font(name)
        return frozenset(face.getBestCmap() or ()) if face is not None else None
    except (OSError, KeyError, fonts.FontNotFoundError):
        return None


def font_problem(doc, entity):
    style = doc.styles.get(entity.dxf.style) if entity.dxf.style in doc.styles else None
    name = style.dxf.font if style is not None else ""
    chars = _font_chars(name)
    if chars is None:
        return {"font": name, "reason": "font_not_measurable"}
    missing = sorted({c for c in drawing_text(entity) if not c.isspace() and ord(c) not in chars})
    return {"font": name, "missing_glyphs": missing} if missing else None


def bounds(entities):
    box = bbox.extents(list(entities))
    return (Vec2(box.extmin), Vec2(box.extmax)) if box.has_data else None


def overlaps(a, b, tol):
    return min(a[1].x, b[1].x) - max(a[0].x, b[0].x) > tol and (
        min(a[1].y, b[1].y) - max(a[0].y, b[0].y) > tol)


def inside(box, region, tol):
    return all(lo-tol <= a <= b <= hi+tol for lo, a, b, hi in zip(region[0],box[0],box[1],region[1]))


def segment_hits_box(a, b, box, tol):
    """Clip a line segment against the open interior of a rectangle."""
    enter, leave = 0., 1.
    for start, delta, low, high in zip(a, b-a, box[0], box[1]):
        low += tol
        high -= tol
        if high <= low:
            return False
        if delta == 0:
            if not low < start < high:
                return False
            continue
        first, last = sorted(((low-start)/delta, (high-start)/delta))
        enter, leave = max(enter, first), min(leave, last)
        if leave <= enter:
            return False
    return True


def crosses(a, b, c, d, tol):
    """Detect an interior crossing, excluding intentional shared endpoints."""
    direction, other = b-a, d-c
    if direction.magnitude <= tol or other.magnitude <= tol:
        return False
    denom = direction.det(other)
    if abs(denom) <= tol*max(direction.magnitude, other.magnitude):
        if abs((c-a).det(direction)) > tol*direction.magnitude:
            return False
        unit = direction.normalize()
        x, y = sorted(((c-a).dot(unit), (d-a).dot(unit)))
        return min(y, direction.magnitude)-max(x, 0.) > tol
    t, u = (c-a).det(other)/denom, (c-a).det(direction)/denom
    return 0 < t < 1 and 0 < u < 1


def segments(entity, precision):
    if entity.dxftype() == "LINE":
        return [(Vec2(entity.dxf.start), Vec2(entity.dxf.end))]
    if entity.dxftype() == "HATCH":
        return HatchRegion(entity,precision).edges
    if entity.dxftype() == "MULTILEADER":
        return [edge for part in entity.virtual_entities() for edge in segments(part,precision)]
    if entity.dxftype() == "LEADER":
        points = list(map(Vec2,entity.vertices))
        return list(zip(points,points[1:]))
    if entity.dxftype() not in OUTLINES:
        return []
    points = list(map(Vec2, path.make_path(entity).flattening(precision, segments=4)))
    return list(zip(points, points[1:]))


def dimension_strokes(entity, parts, tol):
    """Full measurement line and actual rendered extension strokes (offsets,
    overshoots and suppressed sides included). Third field is the witness."""
    a,b = Vec2(entity.dxf.defpoint2),Vec2(entity.dxf.defpoint3)
    axis = Vec2.from_deg_angle(entity.dxf.angle) if entity.dimtype == 0 else (b-a).normalize()
    normal = Vec2(-axis.y,axis.x)
    base = Vec2(entity.dxf.defpoint)
    strokes = [(a+normal*(base-a).dot(normal), b+normal*(base-b).dot(normal), None)]
    for part in parts:
        if part.dxftype() != "LINE":
            continue
        start,end = Vec2(part.dxf.start),Vec2(part.dxf.end)
        delta = end-start
        if delta.magnitude <= tol or abs(delta.dot(normal)) <= tol:
            continue
        direction = delta.normalize()
        for witness in (a,b):
            if abs((start-witness).det(direction)) <= tol:
                strokes.append((start,end,witness))
                break
    return strokes


def stroke_collision(first, second, tol):
    a,b,w = first
    c,d,v = second
    # Adjacent dimensions may intentionally use the same extension line.
    if w is not None and v is not None and w.distance(v) <= tol:
        if abs((b-a).normalize().det((d-c).normalize())) < 1e-10:
            return False
    if not crosses(a,b,c,d,tol):
        return False
    if (w is None)!=(v is None):
        # Adjacent dimensions terminate *on* a through extension. Projection
        # into a rotated basis can move the endpoint a handful of ULPs inside.
        # Limit this exception to a perpendicular, witnessed T joint. Keep
        # visible crossings and even near-end interior hits as conflicts.
        i,j,l,r,p=(a,b,c,d,v) if v is not None else (c,d,a,b,w)
        witness_direction=(r-l).normalize()
        epsilon=min(tol,16*max(math.ulp(x) for point in (i,j,l,r,p) for x in point))
        angular=min(1e-5,1e-11+epsilon/min((j-i).magnitude,(r-l).magnitude))
        if abs((j-i).normalize().dot(witness_direction))<=angular:
            for endpoint in (i,j):
                if (abs((endpoint-p).det(witness_direction))<=epsilon
                        and abs((endpoint-l).det(witness_direction))<=epsilon):
                    return False
    return True


def extension_hits_outline(stroke, edge, tol):
    # A polyline or approximated curve may have a vertex exactly on the
    # extension. Test its vertices as well as the open segment interiors.
    a,b,w = stroke
    c,d,_ = edge
    if w is None:
        return False
    delta = b-a
    length = delta.magnitude
    if length <= tol:
        return False
    direction = delta/length
    for p in (c,d):
        offset = p-a
        if (tol < offset.dot(direction) < length-tol and abs(offset.det(direction)) <= tol
                and p.distance(w) > tol):
            return True
    return False


def obstacle_strokes(entity, parts, precision, tol):
    if entity.dxftype() == "DIMENSION" and entity.dimtype in (0,1):
        return dimension_strokes(entity,parts,tol)
    return [(a,b,None) for a,b in _line_parts(parts,precision)]


def annotation_parts(entity):
    if entity.dxftype() == "DIMENSION":
        return dimension_graphics(entity)
    if entity.dxftype() == "MULTILEADER":
        return list(entity.virtual_entities())
    return [entity]


def dimension_graphics(entity):
    return [part for part in entity.virtual_entities() if part.dxftype() != "POINT"
            and part.dxf.layer.casefold() != "defpoints"]


def model_entities(model, indexed):
    known = {e.dxf.handle for e in indexed.values()}
    yield from indexed.items()
    for entity in model:
        if entity.dxf.handle not in known:
            yield "#" + entity.dxf.handle, entity


def view_region(job):
    from .dxf import sheet_geometry
    if "sheet" not in job:
        return None
    center = Vec2(job["sheet"]["view_center"])
    w, h = sheet_geometry(job["sheet"])[1]
    radius = Vec2(w, h) * (units.viewport_scale(job)/2)
    return center-radius, center+radius


def _line_parts(parts, step):
    return [segment for part in parts for segment in segments(part, step)]


def _label_parts(parts):
    return [part for part in parts if part.dxftype() in TEXT_TYPES]


def features(specs):
    """Expose entity IDs carrying plausible dimension witnesses for review."""
    result = []
    for item in specs:
        kind = item["type"]
        if kind == "line":
            result.append({"id": item["id"], "kinds": ["linear", "aligned"],
                           "witnesses": [item["start"], item["end"]]})
        elif kind in {"circle", "arc"}:
            result.append({"id": item["id"], "kinds": ["radius", "diameter"] if kind == "circle" else ["radius"],
                           "center": item["center"], "radius": item["radius"]})
    return result


def plan(job, doc, *, balance_chains=False):
    """Move only opted-in annotation entities, returning a new explicit manifest."""
    import ezdxf
    from .dxf import FONT_STYLE, indexed

    config = job["drafting"].get("layout", {})
    requested, leaders = set(config.get("dimensions", [])), set(config.get("leaders", []))
    if "sheet" not in job and (requested or leaders):
        raise ValueError("Applying a drafted layout needs a reviewed sheet and scale")
    model = doc.modelspace()
    entities = indexed(model)
    result = deepcopy(job)
    original = {e["id"]: e for e in result["entities"]}
    region = view_region(job)
    tol = units.model_tolerance(job)
    scale = units.viewport_scale(job)
    precision = max(tol, scale*.05)
    pitch = omnigb.style(job)["lane_pitch"]*scale
    max_lanes = config.get("max_lanes", 12)
    obstacles, text_boxes, hatches = [], [], []
    targets = requested | leaders
    stage_ids = {link[end] for link in job["drafting"].get("flow",[]) for end in ("from","to")}
    font_findings = []
    for key, entity in model_entities(model,entities):
        if key in targets:
            continue
        parts = annotation_parts(entity)
        if entity.dxftype() == "HATCH" or (key in stage_ids and entity.dxftype()=="LWPOLYLINE" and entity.closed):
            hatches.append(HatchRegion(entity,precision))
        elif curved(entity):
            hatches.append(Boundary(entity,precision))
        else:
            strokes = obstacle_strokes(entity,parts,precision,tol)
            obstacles.extend((s,entity.dxftype()!="DIMENSION") for s in strokes)
        for part in _label_parts(parts):
            problem = font_problem(doc, part)
            if problem:
                font_findings.append({"id": key, **problem})
            if block := bounds([part]):
                text_boxes.append(block)
    report = {"features": features(job["entities"]), "changes": [], "unplaced": [],
              "font_findings": font_findings}
    if font_findings:
        report["unplaced"].extend({"id": key, "reason": "annotation_font_unverified"} for key in sorted(requested | leaders))
        return result, report

    fixed = FixedInk(obstacles,text_boxes,hatches,tol)
    # Originals are measured in place. Alternatives live only in an isolated
    # renderer: deleting a DIMENSION alone leaks its anonymous geometry block.
    scratch = None
    renders = 0

    def rendered(spec, base):
        nonlocal scratch, renders
        if scratch is None or renders % 64 == 0:
            scratch = ezdxf.new("R2018")
            scratch.styles.new(FONT_STYLE,dxfattribs={"font":job.get("font","Arial.ttf")})
        renders += 1
        return dimensions.draw(scratch.modelspace(),spec | {"base":list(base)},
                               {"layer":spec["layer"]},job,FONT_STYLE)

    cached={}
    def dimension_at(key,base):
        spec=original[key]
        unchanged=base.distance(Vec2(spec["base"]))<=tol
        if unchanged:
            base=Vec2(spec["base"])
        address=(key,base)
        if balance_chains and address in cached:
            return cached[address]
        entity = entities[key] if unchanged else rendered(spec,base)
        parts = dimension_graphics(entity)
        label = bounds(_label_parts(parts))
        extent = bounds(parts)
        accepted=None
        if label and extent and inside(extent,region,tol):
            option = Option.make(list(base),dimension_strokes(entity,parts,tol),label)
            if fixed.clear(option):
                accepted=option
        if balance_chains and len(cached)<8192:
            cached[address]=accepted
        return accepted

    def lanes_for(key):
        spec = original[key]
        previous = Vec2(spec["base"])
        angle = omnigb.axis(spec)
        normal = Vec2(-math.sin(angle),math.cos(angle))
        a,b = Vec2(spec["start"]), Vec2(spec["end"])
        # Project relative to the original base to avoid losing small offsets
        # in survey coordinates.
        low,high = sorted(((a-previous).dot(normal),(b-previous).dot(normal)))
        offsets = {0.}
        for lane in range(1,max_lanes+1):
            offsets.update((low-lane*pitch,high+lane*pitch))
        for offset in sorted(offsets,key=lambda v:(abs(v),v)):
            if offset and abs(offset)<=tol:
                continue
            if option := dimension_at(key,previous+normal*offset):
                yield option

    def routes_for(key):
        old = original[key]["points"]
        a,b = Vec2(old[0]),Vec2(old[-1])
        flow = any(key == link["connector"] for link in job["drafting"].get("flow", []))
        candidates = [old,[a,Vec2(a.x,b.y),b],[a,Vec2(b.x,a.y),b]]
        for lane in range(1,max_lanes+1):
            for offset in (lane*pitch,-lane*pitch):
                y = (a.y+b.y)/2+offset
                x = (a.x+b.x)/2+offset
                candidates.extend(([a,Vec2(a.x,y),Vec2(b.x,y),b],
                                   [a,Vec2(x,a.y),Vec2(x,b.y),b]))
                if flow:
                    # Opposing ports cannot turn along a machine's perimeter.
                    # Step off each face before crossing the intermediate lane.
                    if abs(b.x-a.x) > 4*tol:
                        step = min(pitch,abs(b.x-a.x)/4) * (1 if b.x>a.x else -1)
                        s,t = a.x+step,b.x-step
                        candidates.append([a,Vec2(s,a.y),Vec2(s,y),Vec2(t,y),Vec2(t,b.y),b])
                    if abs(b.y-a.y) > 4*tol:
                        step = min(pitch,abs(b.y-a.y)/4) * (1 if b.y>a.y else -1)
                        s,t = a.y+step,b.y-step
                        candidates.append([a,Vec2(a.x,s),Vec2(x,s),Vec2(x,t),Vec2(b.x,t),b])
        seen = set()
        for points in candidates:
            cads = tuple(map(Vec2,points))
            if cads in seen:
                continue
            seen.add(cads)
            edges = list(zip(cads,cads[1:]))
            if any(c.distance(d)<=tol for c,d in edges) or not inside(bounds_points(cads),region,tol):
                continue
            if any(crosses(c,d,x,y,tol) for i,(c,d) in enumerate(edges) for x,y in edges[i+2:]):
                continue
            option = Option.make(list(map(list,cads)),((c,d,None) for c,d in edges))
            if fixed.clear(option):
                yield option

    for key in sorted(requested):
        for part in _label_parts(dimension_graphics(entities[key])):
            if problem := font_problem(doc,part):
                report["font_findings"].append({"id":key,**problem})
                report["unplaced"].append({"id":key,"reason":"annotation_font_unverified"})
    if report["unplaced"]:
        return result,report

    order = sorted(requested,key=lambda k:(original[k]["expected"],k))+sorted(leaders)
    streams = [lanes_for(k) if k in requested else routes_for(k) for k in order]
    choices,failed,search = solve(streams,tol,budget=max(4096,len(order)*80))
    report["search"] = dict(search,alternative_renders=renders)
    if choices is None:
        key = order[failed]
        reason = ("search_budget" if search["reason"]=="search_budget" else
                  "no_clear_dimension_lane" if key in requested else "no_clear_leader_route")
        report["unplaced"].append({"id":key,"reason":reason})
        report["withheld"] = order
        return result,report
    if balance_chains:
        from .chain_layout import balance
        choices,report["balance"]=balance(job["drafting"].get("chains",[]),order,original,choices,
                lambda k: lanes_for(k) if k in requested else routes_for(k),dimension_at,
                scale=scale,pitch=pitch,max_lanes=max_lanes,tol=tol)
        report["search"]["alternative_renders"]=renders
    for key,selected in zip(order,choices):
        field = "base" if key in requested else "points"
        before = original[key][field]
        if selected.value!=before:
            original[key][field] = selected.value
            report["changes"].append({"id":key,"field":field,"before":before,"after":selected.value})
    return result,report


def bounds_points(points):
    xs, ys = zip(*points)
    return Vec2(min(xs), min(ys)), Vec2(max(xs), max(ys))
