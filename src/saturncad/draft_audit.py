"""Evidence-based drafting checks shared by build, audit and OQA."""
from collections import defaultdict
import math

from ezdxf.math import Vec2

from . import draft_layout as layout, omnigb, units
from .spatial import BoxIndex, candidate_pairs, envelope
from .regions import Boundary, HatchRegion, curved, xy
from .topology_geometry import Edge, contacts


def point_on_line(pos,a,b,tol):
    """Compatibility entry for a point on a finite segment."""
    from .regions import _within
    return _within(Edge(xy(a),xy(b)),xy(pos),tol)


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
    links = config.get("flow", [])
    if not links:
        return
    nodes={}
    for key in sorted({item[end] for item in links for end in ("from","to")}):
        node=entities.get(key)
        if node is not None and node.dxftype()=="LWPOLYLINE" and node.closed:
            nodes[key]=HatchRegion(node,tol)
    names=list(nodes)
    index=BoxIndex(nodes[n].extent for n in names)
    entries=[]
    for item in links:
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
            edges=[Edge(xy(p),xy(q)) for p,q in zip(points,points[1:]) if p!=q]
            if len(edges)+1!=len(points):
                _issue(findings,"flow_degenerate_segment","A",id=c)
        elif wire.dxftype() in {"LINE","LWPOLYLINE"}:
            edges=Boundary(wire,tol).curves
            _issue(findings, "flow_direction_symbol", "C", id=c)
        else:
            _issue(findings,"flow_invalid_connector","A",id=c)
            continue
        if (not edges or not nodes[a].on_edge((edges[0].a.real,edges[0].a.imag),tol)
                or not nodes[b].on_edge((edges[-1].b.real,edges[-1].b.imag),tol)):
            _issue(findings, "flow_endpoint_or_direction", "A", ids=[a,b,c])
        through={names[i] for edge in edges for i in index.query(edge.box(),tol)
                 if nodes[names[i]].hits_curve(edge,tol)}
        for name in sorted(through):
            _issue(findings,"flow_through_node","A",ids=[c,name])
        entries.extend((c,edge) for edge in edges)
        if label := item.get("label"):
            if label not in entities:
                _issue(findings, "flow_label_missing", "A", ids=[b,label])
                continue
            if problem := layout.font_problem(last.doc,entities[label]):
                _issue(findings, "flow_label_font", "C", id=label, **problem)
                continue
            bounds = layout.bounds([entities[label]])
            if not bounds or not nodes[b].encloses_box(bounds,tol):
                _issue(findings, "flow_label_outside_node", "A", ids=[b,label])
    seen=set()
    for i,j in candidate_pairs([edge.box() for _,edge in entries],tol):
        a,e=entries[i]
        b,f=entries[j]
        pair=tuple(sorted((a,b)))
        if a==b or pair in seen:
            continue
        overlap,points=contacts(e,f)
        eps=max(e.epsilon,f.epsilon)
        if overlap or any(min(abs(p-v) for v in (e.a,e.b,f.a,f.b))>eps for p in points):
            seen.add(pair)
            _issue(findings,"flow_crossing","B",ids=list(pair))


def box_corners(bounds):
    a,b = bounds
    return a, Vec2(b.x,a.y), b, Vec2(a.x,b.y)


def _paper(doc, job, findings):
    from .dxf import drawing_app, plotsize
    prefix = drawing_app(doc)
    layout_name = prefix + "_SHEET"
    frame_layer = "_" + prefix.casefold() + "_frame"
    sheet = job.get("sheet")
    config = job["drafting"]
    if not sheet:
        _issue(findings,"paper_review","C",reason="no_paper_expectations")
        return
    tol = job.get("tolerance_mm", .01)
    paper = config.get("paper")
    if paper and any(abs(a-b) > tol for a,b in zip(sorted(omnigb.PAPER_MM[paper]),sorted(sheet["size_mm"]))):
        _issue(findings,"declared_paper_size","A",paper=paper, actual=sheet["size_mm"])
    if layout_name not in doc.layout_names():
        return
    if not sheet.get("include_title_block",True):
        page = doc.layouts.get(layout_name)
        if any(e.dxf.layer.casefold() == frame_layer for e in page.query("TEXT LINE")):
            _issue(findings,"unexpected_title_block","A")
        return
    left,bottom,right,top = plotsize(sheet)
    mm = units.paper_mm_per_unit(sheet)
    title_cell = (Vec2(right-160,bottom),Vec2(right,bottom+38))
    frame_layer = "_saturncad_frame"
    page = doc.layouts.get(layout_name)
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
        if title.dxf.style != prefix + "_TEXT":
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
    for i,j in candidate_pairs([envelope(a,b) for _,a,b in lines],tolerance):
        key,a,b=lines[i]
        other,c,d=lines[j]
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
    obstacles, annotations, hatches, curves = [], [], [], []
    planned=set(config.get("layout",{}).get("dimensions",()))
    space=doc.modelspace()
    # A purely geometric model has no candidate ink to collide with. Avoid
    # flattening its curves or duplicating every edge in the obstacle table.
    kinds={e.dxftype() for e in space}
    routes=bool(kinds.intersection({"DIMENSION","LEADER","MULTILEADER"}))
    has_labels=routes or bool(kinds.intersection(layout.TEXT_TYPES))
    for key,entity in layout.model_entities(space,entities):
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
            if (has_labels and entity.dxf.layer.casefold() in critical_layers
                    and entity.dxftype()!="HATCH" and not curved(entity)):
                critical.extend((key, c,d) for c,d in layout.segments(entity, precision))
        if entity.dxftype() == "HATCH":
            hatches.append((key,layout.HatchRegion(entity,precision)))
        elif has_labels and curved(entity):
            curves.append((key,Boundary(entity,precision),entity.dxf.layer.casefold() in critical_layers))
        elif routes:
            strokes = layout.obstacle_strokes(entity,parts,precision,tol)
            obstacles.extend((key,s,entity.dxftype()!="DIMENSION") for s in strokes)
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
    # Independent traversal of actual rendered entities. Only the broad phase
    # is shared with planning. The candidate assignments are not consulted.
    lines = BoxIndex(envelope(s[0],s[1]) for _,s,_ in obstacles) if annotations else None
    texts = BoxIndex(envelope(*box) for _,box in labels)
    fills = BoxIndex(hatch.extent for _,hatch in hatches)
    arcs = BoxIndex(curve.extent for _,curve,_ in curves)
    for key,strokes in annotations:
        hit_fills = set()
        for s in strokes:
            a,b,witness = s
            area = envelope(a,b)
            touched = {hatches[i][0] for i in fills.query(area,tol) if hatches[i][1].hits(a,b,tol)}
            hit_fills.update(touched)
            measurement=(witness is None and entities.get(key) is not None
                         and entities[key].dxftype()=="DIMENSION" and entities[key].dimtype in (0,1))
            if witness is None and not measurement:
                continue
            collisions = set(touched)
            for i in arcs.query(area,tol):
                owner,curve,_=curves[i]
                if owner!=key and curve.hits(a,b,tol,witness):
                    collisions.add(owner)
            for i in lines.query(area,tol):
                owner,edge,outline = obstacles[i]
                if owner!=key and (not measurement or outline) and (layout.stroke_collision(s,edge,tol) or
                                   (outline and layout.extension_hits_outline(s,edge,tol))):
                    collisions.add(owner)
            for i in texts.query(area,tol):
                owner,box = labels[i]
                if owner!=key and layout.segment_hits_box(a,b,box,tol):
                    collisions.add(owner)
            for owner in sorted(collisions):
                if measurement:
                    _issue(findings,"dimension_line_collision","A" if key in planned else "B",ids=[key,owner])
                else:
                    _issue(findings,"dimension_extension_collision","A",ids=[key,owner],witness=list(witness))
        for owner in sorted(hit_fills):
            _issue(findings,"annotation_hatch_collision","A",ids=[key,owner])
    for i,j in candidate_pairs([envelope(*box) for _,box in labels],tol):
        key,box = labels[i]
        other,candidate = labels[j]
        if other != key and layout.overlaps(box,candidate,tol):
            first = text_outlines.get(id(box)) or box_corners(box)
            second = text_outlines.get(id(candidate)) or box_corners(candidate)
            if outlines_overlap(first,second,tol):
                _issue(findings,"annotation_overlap","B",ids=[key,other])
    important = BoxIndex(envelope(a,b) for _,a,b in critical) if labels else None
    for key,box in labels:
        area = envelope(*box)
        for i in fills.query(area,tol):
            owner,hatch = hatches[i]
            if hatch.hits_box(box,tol):
                _issue(findings,"annotation_hatch_collision","A",ids=[key,owner],part="text")
        for i in arcs.query(area,tol):
            owner,curve,is_critical=curves[i]
            if is_critical and curve.hits_box(box,tol):
                _issue(findings,"annotation_over_critical_geometry","A",ids=[key,owner])
                break
        for i in important.query(area,tol):
            source,a,b = critical[i]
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
