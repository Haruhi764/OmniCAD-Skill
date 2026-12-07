"""Plan local annotation edits against the geometry already in a manifest."""
from copy import deepcopy
from functools import lru_cache
import math

from ezdxf import bbox, path
from ezdxf.fonts import fonts
from ezdxf.math import Vec2, is_point_in_polygon_2d

from . import dimensions, omnigb, units
from .formal import drawing_text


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


class HatchRegion:
    """Projected material footprint. Pattern strokes never define obstacles."""
    def __init__(self, entity, precision):
        self.rings = []
        for boundary in entity.paths.rendering_paths(entity.dxf.hatch_style):
            loop = path.from_hatch_boundary_path(boundary, entity.ocs(), entity.dxf.elevation.z)
            for subpath in loop.sub_paths():
                ring = list(map(Vec2, subpath.flattening(precision, segments=8)))
                if len(ring) < 3:
                    raise ValueError(f"Degenerate hatch boundary on {entity.dxf.handle}")
                if ring[-1] != ring[0]:
                    ring.append(ring[0])
                self.rings.append(ring)
        self.edges = [(a,b) for ring in self.rings for a,b in zip(ring,ring[1:])]

    def contains(self, point, tol):
        depth = 0
        for ring in self.rings:
            side = is_point_in_polygon_2d(point, ring, tol)
            if side == 0:
                return False
            depth += side > 0
        return bool(depth % 2)

    def hits(self, a, b, tol):
        direction = b-a
        if direction.magnitude <= tol:
            return self.contains(a,tol)
        # Split at vertex contacts too: a diagonal may enter and leave a
        # polygon precisely through its vertices without a proper crossing.
        cuts = [0.,1.]
        for c,d in self.edges:
            if crosses(a,b,c,d,tol):
                return True
            edge = d-c
            denom = direction.det(edge)
            if denom:
                t = (c-a).det(edge)/denom
                u = (c-a).det(direction)/denom
                if 0 < t < 1 and 0 <= u <= 1:
                    cuts.append(t)
        cuts.sort()
        return any(self.contains(a+direction*((t+u)/2),tol)
                   for t,u in zip(cuts,cuts[1:]) if (u-t)*direction.magnitude > tol)

    def hits_box(self, box, tol):
        a,b = box
        corners = (a,Vec2(a.x,b.y),b,Vec2(b.x,a.y),a)
        return (any(self.hits(c,d,tol) for c,d in zip(corners,corners[1:]))
                or any(segment_hits_box(c,d,box,tol) for c,d in self.edges)
                or self.contains((a+b)*.5,tol))


def segments(entity, precision):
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
    return crosses(a,b,c,d,tol)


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


def plan(job, doc):
    """Move only opted-in annotation entities, returning a new explicit manifest."""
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
    obstacles, outlines, text_boxes, hatches = [], [], [], []
    font_findings = []
    for key, entity in model_entities(model,entities):
        if key in requested | leaders:
            continue
        parts = annotation_parts(entity)
        if entity.dxftype() == "HATCH":
            hatches.append(HatchRegion(entity,precision))
        else:
            strokes = obstacle_strokes(entity,parts,precision,tol)
            obstacles.extend(strokes)
            if entity.dxftype() != "DIMENSION":
                outlines.extend(strokes)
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

    for key in sorted(requested, key=lambda k: (original[k]["expected"], k)):
        spec = original[key]
        problems = [problem for part in _label_parts(dimension_graphics(entities[key]))
                    if (problem := font_problem(doc, part))]
        if problems:
            report["font_findings"].extend({"id": key, **problem} for problem in problems)
            report["unplaced"].append({"id": key, "reason": "annotation_font_unverified"})
            continue
        previous = Vec2(spec["base"])
        angle = omnigb.axis(spec)
        normal = Vec2(-math.sin(angle), math.cos(angle))
        a, b = Vec2(spec["start"]), Vec2(spec["end"])
        low, high = sorted((a.dot(normal), b.dot(normal)))
        lanes = [previous]
        for lane in range(max_lanes):
            offset = (lane+1)*pitch
            lanes.extend((previous+normal*(target-previous.dot(normal))
                          for target in (low-offset, high+offset)))
        for base in sorted(lanes, key=lambda candidate: candidate.distance(previous)):
            candidate = spec | {"base": list(base)}
            entity = dimensions.draw(model, candidate, {"layer": spec["layer"]}, job, FONT_STYLE)
            parts = dimension_graphics(entity)
            label = bounds(_label_parts(parts))
            strokes = dimension_strokes(entity,parts,tol)
            all_bounds = bounds(parts)
            model.delete_entity(entity)
            if (not label or not all_bounds or not inside(all_bounds, region, tol)
                    or any(overlaps(label, box, tol) or any(segment_hits_box(x,y,box,tol)
                           for x,y,_ in strokes) for box in text_boxes)
                    or any(segment_hits_box(c,d,label,tol) for c,d,_ in obstacles)
                    or any(stroke_collision(s,o,tol) for s in strokes for o in obstacles)
                    or any(extension_hits_outline(s,o,tol) for s in strokes if s[2] is not None for o in outlines)
                    or any(h.hits_box(label,tol) or any(h.hits(x,y,tol) for x,y,_ in strokes)
                           for h in hatches)):
                continue
            spec["base"] = list(base)
            obstacles.extend(strokes)
            text_boxes.append(label)
            if base.distance(previous) > tol:
                report["changes"].append({"id": key, "field": "base", "before": list(previous), "after": list(base)})
            break
        else:
            report["unplaced"].append({"id": key, "reason": "no_clear_dimension_lane"})

    for key in sorted(leaders):
        spec = original[key]
        field = "points"
        old = [list(p) for p in spec[field]]
        a, b = Vec2(old[0]), Vec2(old[-1])
        candidates = [old, [a, Vec2(a.x,b.y), b], [a, Vec2(b.x,a.y), b]]
        for lane in range(1, max_lanes+1):
            for offset in (lane*pitch, -lane*pitch):
                y = (a.y+b.y)/2+offset
                x = (a.x+b.x)/2+offset
                candidates.extend(([a, Vec2(a.x,y), Vec2(b.x,y), b],
                                   [a, Vec2(x,a.y), Vec2(x,b.y), b]))
        for points in candidates:
            cads = list(map(Vec2, points))
            edges = list(zip(cads,cads[1:]))
            if any(c.distance(d) <= tol for c,d in edges) or not inside(bounds_points(cads),region,tol):
                continue
            if any(any(crosses(c,d,x,y,tol) for x,y,_ in obstacles) or
                   any(h.hits(c,d,tol) for h in hatches) or
                   any(segment_hits_box(c,d,box,tol) for box in text_boxes) for c,d in edges):
                continue
            obstacles.extend((c,d,None) for c,d in edges)
            spec[field] = list(map(list,cads))
            if spec[field] != old:
                report["changes"].append({"id": key,"field":field,"before":old,"after":spec[field]})
            break
        else:
            report["unplaced"].append({"id": key, "reason": "no_clear_leader_route"})
    return result, report


def bounds_points(points):
    xs, ys = zip(*points)
    return Vec2(min(xs), min(ys)), Vec2(max(xs), max(ys))
