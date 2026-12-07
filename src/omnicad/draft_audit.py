"""Evidence-based drafting checks shared by build, audit and OQA."""
from collections import defaultdict
import math

from ezdxf.math import Vec2, is_point_in_polygon_2d

from . import draft_layout as layout, omnigb, units


def _issue(findings, code, severity, **evidence):
    findings.append({"check": code, "severity": severity, **evidence})


def _chains(config, entities, specs, tol, findings):
    for chain in config.get("chains", []):
        keys = chain["dimensions"] + ([chain["total"]] if "total" in chain else [])
        if any(key not in entities or entities[key].dxftype() != "DIMENSION" for key in keys):
            _issue(findings, "chain_missing_dimension", "A", chain=chain["id"], ids=keys)
            continue
        axis = Vec2.from_angle(omnigb.axis(specs[keys[0]]))
        normal = Vec2(-axis.y, axis.x)
        origin = Vec2(entities[keys[0]].dxf.defpoint2)
        points = [(Vec2(entities[key].dxf.defpoint2)-origin,
                   Vec2(entities[key].dxf.defpoint3)-origin) for key in keys]
        direction = points[0][1].dot(axis)
        if direction < 0:
            axis = -axis
        if any(abs(vector.dot(normal)) > tol for pair in points for vector in pair):
            _issue(findings, "chain_non_collinear", "A", chain=chain["id"], ids=keys)
            continue
        spans = [(a.dot(axis), b.dot(axis), entities[key].get_measurement())
                 for (a,b),key in zip(points,keys)]
        total = spans.pop() if "total" in chain else None
        for problem in omnigb.chain_issues(spans, total, tol):
            _issue(findings, problem, "A", chain=chain["id"], ids=keys)


def _connectors(config, entities, tol, findings):
    entries = []
    for item in config.get("flow", []):
        a, b, c = (item[key] for key in ("from", "to", "connector"))
        if any(key not in entities for key in (a,b,c)):
            _issue(findings, "flow_missing_entity", "A", ids=[a,b,c])
            continue
        first, last, wire = (entities[key] for key in (a,b,c))
        if first.dxftype() != "LWPOLYLINE" or last.dxftype() != "LWPOLYLINE" or not first.closed or not last.closed:
            _issue(findings, "flow_open_node", "A", ids=[a,b])
            continue
        if wire.dxftype() == "LEADER":
            # A LEADER lists the arrow (destination) vertex first.
            points = list(map(Vec2, reversed(wire.vertices)))
            if not wire.dxf.has_arrowhead:
                _issue(findings, "flow_arrow_missing", "A", id=c)
        else:
            edges = layout.segments(wire, tol)
            points = [edges[0][0], *(edge[1] for edge in edges)] if edges else []
        perimeters = [layout.segments(obj,tol) for obj in (first,last)]
        if len(points) < 2 or not all(any(point_on_line(pos,*edge,tol) for edge in outline)
                                      for pos,outline in zip((points[0],points[-1]),perimeters)):
            _issue(findings, "flow_endpoint_or_direction", "A", ids=[a,b,c])
        if wire.dxftype() != "LEADER":
            _issue(findings, "flow_direction_symbol", "C", id=c)
        for other,edges in entries:
            if any(layout.crosses(start,end,x,y,tol) for start,end in zip(points,points[1:]) for x,y in edges):
                _issue(findings, "flow_crossing", "B", ids=[other,c])
        entries.append((c,list(zip(points,points[1:]))))
        if label := item.get("label"):
            if label not in entities:
                _issue(findings, "flow_label_missing", "A", ids=[b,label])
                continue
            if problem := layout.font_problem(last.doc,entities[label]):
                _issue(findings, "flow_label_font", "C", id=label, **problem)
                continue
            bounds = layout.bounds([entities[label]])
            polygon = [point for point,_ in perimeters[1]]
            if not bounds or len(polygon) < 3 or any(is_point_in_polygon_2d(pos,polygon,tol) < 0
                                                     for pos in box_corners(bounds)):
                _issue(findings, "flow_label_outside_node", "A", ids=[b,label])


def box_corners(bounds):
    a,b = bounds
    return a, Vec2(b.x,a.y), b, Vec2(a.x,b.y)


def point_on_line(pos, a, b, tol):
    direction = b-a
    if direction.magnitude <= tol:
        return pos.distance(a) <= tol
    unit = direction.normalize()
    offset = pos-a
    return abs(offset.det(unit)) <= tol and -tol <= offset.dot(unit) <= direction.magnitude+tol


def _paper(doc, job, findings):
    from .dxf import FONT_STYLE, LAYOUT, plotsize
    sheet = job.get("sheet")
    config = job["drafting"]
    if not sheet:
        _issue(findings,"paper_review","C",reason="no_paper_expectations")
        return
    tol = job.get("tolerance_mm", .01)
    paper = config.get("paper")
    if paper and any(abs(a-b) > tol for a,b in zip(sorted(omnigb.PAPER_MM[paper]),sorted(sheet["size_mm"]))):
        _issue(findings,"declared_paper_size","A",paper=paper, actual=sheet["size_mm"])
    if LAYOUT not in doc.layout_names():
        return
    if not sheet.get("include_title_block",True):
        page = doc.layouts.get(LAYOUT)
        if any(e.dxf.layer.casefold() == "_omnicad_frame" for e in page.query("TEXT LINE")):
            _issue(findings,"unexpected_title_block","A")
        return
    left,bottom,right,top = plotsize(sheet)
    mm = units.paper_mm_per_unit(sheet)
    title_cell = (Vec2(right-160,bottom),Vec2(right,bottom+38))
    frame_layer = "_omnicad_frame"
    page = doc.layouts.get(LAYOUT)
    frame = [e for e in page.query("LWPOLYLINE") if e.dxf.layer.casefold() == frame_layer]
    corners = [Vec2(right-160,bottom),Vec2(right,bottom),Vec2(right,bottom+38),Vec2(right-160,bottom+38)]
    if (len(frame) != 1+int(sheet.get("include_frame",True)) or not frame[-1].closed or len(frame[-1]) != 4
            or any(not any((Vec2(p)*mm).distance(corner) <= tol for p in frame[-1].get_points("xy"))
                   for corner in corners)):
        _issue(findings,"title_block_geometry","A")
    titles = [e for e in page.query("TEXT") if e.dxf.layer.casefold() == frame_layer]
    expected = [job["title"], f'{job["drawing_id"]}   1:{sheet["scale_denominator"]:g}']
    if sorted(e.dxf.text for e in titles) != sorted(expected):
        _issue(findings,"title_block_contents","A")
    for title in titles:
        problem = layout.font_problem(doc,title)
        box = layout.bounds([title])
        if problem:
            _issue(findings,"title_font_review","C",handle=title.dxf.handle,**problem)
        elif not box or not layout.inside(tuple(p*mm for p in box),title_cell,tol):
            _issue(findings,"title_block_text_outside","A",handle=title.dxf.handle)
        if title.dxf.style != FONT_STYLE:
            _issue(findings,"title_text_style","B",handle=title.dxf.handle)


def _dimension_line(entity):
    a,b = Vec2(entity.dxf.defpoint2),Vec2(entity.dxf.defpoint3)
    if entity.dimtype == 0:
        axis = Vec2.from_deg_angle(entity.dxf.angle)
    elif a != b:
        axis = (b-a).normalize()
    else:
        return a,b
    normal = Vec2(-axis.y,axis.x)
    base = Vec2(entity.dxf.defpoint)
    return a+normal*(base-a).dot(normal), b+normal*(base-b).dot(normal)


def _dimension_line_conflicts(lines, tolerance, findings):
    ordered = sorted(lines,key=lambda row: min(row[1].x,row[2].x))
    for index,(key,a,b) in enumerate(ordered):
        for other_index in range(index+1,len(ordered)):
            other,c,d = ordered[other_index]
            if min(c.x,d.x) > max(a.x,b.x)+tolerance:
                break
            if layout.crosses(a,b,c,d,tolerance):
                _issue(findings,"dimension_lines_cross_or_overlap","B",ids=[key,other])


def inspect(doc, job, entities):
    from .dxf import outlines_overlap, text_outline

    config = job["drafting"]
    findings = []
    tol = units.model_tolerance(job)
    scale = units.viewport_scale(job)
    precision = max(tol, scale*.05)
    specs = {item["id"]: item for item in job["entities"]}
    measured_spans = defaultdict(list)
    labels = []
    critical = []
    text_outlines = {}
    dimension_lines = []
    region = layout.view_region(job)
    critical_layers = {name.casefold() for name in config.get("critical_layers",[])}
    obstacles, outlines, annotations, hatches = [], [], [], []
    for key,entity in layout.model_entities(doc.modelspace(),entities):
        kind = specs.get(key,{}).get("type")
        if entity.dxftype() == "DIMENSION":
            if (target := config.get("dimension_layer")) and entity.dxf.layer.casefold() != target.casefold():
                _issue(findings,"dimension_layer","B",id=key,expected=target,actual=entity.dxf.layer)
            if kind in omnigb.LINEAR and entity.dimtype in (0,1):
                a,b = (tuple(round(x/tol) for x in Vec2(entity.dxf.get(attr))) for attr in ("defpoint2","defpoint3"))
                angle = round(math.degrees(omnigb.axis(specs[key])) % 180,6)
                measured_spans[(tuple(sorted((a,b))),angle)].append(key)
                dimension_lines.append((key,*_dimension_line(entity)))
            parts = layout.dimension_graphics(entity)
        else:
            parts = layout.annotation_parts(entity)
            if entity.dxf.layer.casefold() in critical_layers:
                critical.extend((key, c,d) for c,d in layout.segments(entity, precision))
        if entity.dxftype() == "HATCH":
            hatches.append((key,layout.HatchRegion(entity,precision)))
        else:
            strokes = layout.obstacle_strokes(entity,parts,precision,tol)
            obstacles.extend((key,s) for s in strokes)
            if entity.dxftype() != "DIMENSION":
                outlines.extend((key,s) for s in strokes)
            if entity.dxftype() in {"DIMENSION","LEADER","MULTILEADER"}:
                annotations.append((key,strokes))
        for part in (item for item in parts if item.dxftype() in layout.TEXT_TYPES):
            if problem := layout.font_problem(doc, part):
                _issue(findings,"annotation_font","C",id=key,**problem)
                continue
            if box := layout.bounds([part]):
                labels.append((key,box))
                if part.dxftype() == "TEXT":
                    text_outlines[id(box)] = text_outline(part)
                if region and not layout.inside(box,region,tol):
                    _issue(findings,"annotation_outside_view","A",id=key)
    for ids in measured_spans.values():
        if len(ids) > 1:
            _issue(findings,"repeated_witnesses","B",ids=ids)
    _dimension_line_conflicts(dimension_lines,tol,findings)
    for key,strokes in annotations:
        for owner,hatch in hatches:
            if any(hatch.hits(a,b,tol) for a,b,_ in strokes):
                _issue(findings,"annotation_hatch_collision","A",ids=[key,owner])
        for s in strokes:
            a,b,witness = s
            if witness is None:
                continue
            collisions = {owner for owner,o in obstacles
                          if owner != key and layout.stroke_collision(s,o,tol)}
            collisions.update(owner for owner,o in outlines if layout.extension_hits_outline(s,o,tol))
            collisions.update(owner for owner,box in labels
                              if owner != key and layout.segment_hits_box(a,b,box,tol))
            collisions.update(owner for owner,hatch in hatches if hatch.hits(a,b,tol))
            for owner in sorted(collisions):
                _issue(findings,"dimension_extension_collision","A",ids=[key,owner],witness=list(witness))
    for key,box in labels:
        for owner,hatch in hatches:
            if hatch.hits_box(box,tol):
                _issue(findings,"annotation_hatch_collision","A",ids=[key,owner],part="text")
    labels.sort(key=lambda item:item[1][0].x)
    for index,(key,box) in enumerate(labels):
        for next_index in range(index+1,len(labels)):
            other,candidate = labels[next_index]
            if candidate[0].x >= box[1].x-tol:
                break
            if other != key and layout.overlaps(box,candidate,tol):
                first = text_outlines.get(id(box)) or box_corners(box)
                second = text_outlines.get(id(candidate)) or box_corners(candidate)
                if outlines_overlap(first,second,tol):
                    _issue(findings,"annotation_overlap","B",ids=[key,other])
        for source,a,b in critical:
            if layout.segment_hits_box(a,b,box,tol):
                _issue(findings,"annotation_over_critical_geometry","A",ids=[key,source])
                break
    _chains(config,entities,specs,tol,findings)
    _connectors(config,entities,tol,findings)
    _paper(doc,job,findings)
    for key in config.get("required_dimensions",[]):
        if key not in entities or entities[key].dxftype() != "DIMENSION":
            _issue(findings,"missing_required_dimension","A",id=key)
    if any(spec["type"] in omnigb.DIMENSIONS for spec in specs.values()):
        _issue(findings,"dimension_association_review","C",reason="explicit_witnesses_without_verified_object_links")
    _issue(findings,"standard_clause_review","C",reason="catalog_and_drafting_checks_only")
    return {"profile":config["profile"],"sources":omnigb.sources(config["profile"]),
            "preset_origin":"editable_project_defaults","findings":findings}
