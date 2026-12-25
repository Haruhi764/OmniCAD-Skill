"""Offline differential measurements of paired ASCII DXF / CAD plot captures.

This reader targets these captures' 2D primitive and linear-dimension subset.
It imports no drafting or acceptance code, CAD API, external font or PDF viewer.
All source paths are fixed relative to the evidence directory. No path from
a drawing, PDF, log or request is opened. The only writes are new JSON files.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import stat
import struct
import zlib

CASES = ("office", "inch", "M-01", "M-03", "C-01", "S-01")
ROOT = Path(".local/evidence")
OUTPUT = "independent-readback"
EPS = 1e-7  # model units; numeric comparison only, not a fabrication tolerance
PAPER = 0.001  # mm; accommodates single precision paper width in one capture
SUPPORTED = {"LWPOLYLINE", "LINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE",
             "HATCH", "TEXT", "MTEXT", "MULTILEADER", "DIMENSION"}


def digest(data):
    return sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def finite(v):
    x = float(v)
    require(math.isfinite(x), "nonfinite DXF value")
    return x


def same(a, b, tol=EPS):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a-b) <= tol
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], tol) for k in a)
    return a == b


def typed(c, v):
    if (10 <= c <= 99 or 110 <= c <= 149 or 160 <= c <= 179 or
            210 <= c <= 239 or 270 <= c <= 299 or 370 <= c <= 389 or
            400 <= c <= 409 or 420 <= c <= 429 or 440 <= c <= 469 or
            1010 <= c <= 1071):
        return finite(v)
    return v


@dataclass
class Record:
    tags: list

    @property
    def kind(self):
        return self.tags[0][1]

    def all(self, code):
        return [v for c, v in self.tags if c == code]

    def get(self, code, default=""):
        return next((v for c, v in self.tags if c == code), default)

    def num(self, code, default=0):
        return finite(self.get(code, default))

    def integer(self, code, default=0):
        return int(self.get(code, default))

    def pt(self, code):
        return self.num(code), self.num(code+10)

    def points(self, code):
        x, y = self.all(code), self.all(code+10)
        require(len(x) == len(y), "incomplete point array")
        return [(finite(a), finite(b)) for a, b in zip(x, y)]

    def sub(self, tag):
        return Record(self.tags[self.tags.index((100, tag))+1:])

    def identity(self):
        result = []
        active = False
        for c, v in self.tags:
            if c == 1001:
                active = v in ("SATURNCAD", "OMNICAD")
            elif active and c == 1000:
                result.append(v)
        require(len(result) == 1 and result[0], "missing or ambiguous model XDATA @"+self.get(5))
        return result[0]


def records(blob):
    lines = blob.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    require(len(lines) % 2 == 0, "truncated DXF tag")
    tags = []
    for line in range(0, len(lines), 2):
        code, value = int(lines[line]), lines[line+1]
        if code == 0 and tags:
            yield Record(tags)
            tags = []
        tags.append((code, value))
    require(tags == [(0, "EOF")], "expected terminal EOF")


def add_unique(table, name, item):
    require(bool(name) and name not in table, "missing or duplicate key "+name)
    table[name] = item


class Drawing:
    def __init__(self, blob):
        self.layers, self.styles, self.ltypes, self.dimstyles = {}, {}, {}, {}
        self.layouts, self.owners, self.blocks, self.model = {}, {}, {}, {}
        self.paper, self.header, self.ids = defaultdict(list), {}, {}
        section = block = ""
        tables = {"LAYER": self.layers, "STYLE": self.styles, "LTYPE": self.ltypes,
                  "DIMSTYLE": self.dimstyles, "BLOCK_RECORD": self.owners}
        for r in records(blob):
            t = r.kind
            if t == "SECTION":
                section = r.get(2)
                if section == "HEADER":
                    for j, (code, key) in enumerate(r.tags):
                        if code == 9:
                            self.header[key.lstrip("$")] = r.tags[j+1][1].strip()
                continue
            if t == "ENDSEC":
                section = ""
                continue
            if section == "TABLES" and t in tables:
                name = r.get(5) if t == "BLOCK_RECORD" else r.get(2).casefold()
                add_unique(tables[t], name, r)
                if r.get(5):
                    self.ids[r.get(5)] = r.get(2)
            elif section == "OBJECTS" and t == "LAYOUT":
                add_unique(self.layouts, r.sub("AcDbLayout").get(1), r)
            elif section == "BLOCKS":
                if t == "BLOCK":
                    block = r.get(2)
                    add_unique(self.blocks, block, [])
                elif t == "ENDBLK":
                    block = ""
                elif block.lower().startswith("*paper_space"):
                    self.paper[block].append(r)
                else:
                    self.blocks[block].append(r)
            elif section == "ENTITIES":
                # A reactor also uses 330. The owner is the last one before AcDbEntity.
                owner = Record(r.tags[:r.tags.index((100, "AcDbEntity"))]).all(330)[-1]
                name = self.owners[owner].get(2)
                if name.casefold() == "*model_space":
                    require(r.integer(67) == 0, "inconsistent model ownership")
                    add_unique(self.model, r.identity(), r)
                else:
                    require(name.lower().startswith("*paper_space") and r.integer(67) == 1,
                            "inconsistent paper ownership")
                    self.paper[name].append(r)
        require(self.model and not self.blocks.get("*Model_Space"), "unexpected model storage")
        self.unit = {1: 25.4, 4: 1.0}[int(self.header["INSUNITS"])]

    def appearance(self, r):
        layer = self.layers[r.get(8).casefold()]
        colour, weight = r.integer(62, 256), r.integer(370, -1)
        style = r.get(6, "BYLAYER").upper()
        return {
            "layer": r.get(8), "aci": abs(layer.integer(62)) if colour == 256 else colour,
            "rgb": r.get(420, layer.get(420) if colour == 256 else ""),
            "weight_001mm": layer.integer(370, -3) if weight == -1 else weight,
            "linetype": layer.get(6).upper() if style == "BYLAYER" else style,
            "visible": not (r.integer(60) or layer.integer(70) & 1 or layer.integer(62) < 0),
            "plot": bool(layer.integer(290, 1)),
        }


def grouped(r):
    d = defaultdict(list)
    for c, v in r.tags:
        # Binary MLEADER cache is opaque. Retain a fingerprint, never interpret it.
        d[c].append(v if c != 310 else digest(v.encode()))
    return dict(d)


def raw_delta(a, b):
    u, v = grouped(a), grouped(b)
    return {str(k): [u.get(k), v.get(k)] for k in sorted(u.keys() | v.keys())
            if u.get(k) != v.get(k)}


def anchor(r):
    return r.pt(11) if r.kind == "TEXT" and (r.integer(72) or r.integer(73)) else r.pt(10)


def orientation(r):
    if r.kind == "MTEXT" and r.all(11):
        return math.degrees(math.atan2(r.num(21), r.num(11))) % 360
    return r.num(50) % 360


def content(r):
    if r.kind == "MULTILEADER":
        return r.get(304)
    return "".join(r.all(3))+r.get(1) if r.kind == "MTEXT" else r.get(1)


def _leader_parts(r):
    """Walk the captured AcDbMLeader grammar in file order, before grouping."""
    outer, context, cluster, line = {}, {}, {}, {}
    scopes = (outer, context, cluster, line)
    # A 90 inside a line can repeat for breaks. Only the cluster's 90 is its ID.
    fields = ((90, 91, 92, 93, 171), (90, 91, 92, 93), (90,), (91, 92))
    tokens, review, slots = [], [], []
    clusters, lines = set(), set()
    depth, started = -1, False
    for i, (c, v) in enumerate(r.tags):
        if c in (5, 330, 160, 310):
            continue
        token = (c, typed(c, v))
        tokens.append(token)
        if c in (100, 1001):
            require(depth <= 0, "interrupted leader scope")
            require(c != 1001 or started, "XDATA before leader subclass")
            depth = -1
            if (c, v) == (100, "AcDbMLeader"):
                require(not started, "duplicate leader subclass")
                started, depth = True, 0
        elif depth < 0:
            pass  # AcDbEntity and XDATA cannot supply any of the fields below.
        elif c == 300:
            require(depth == 0 and v == "CONTEXT_DATA{" and not context, "leader context")
            depth = 1
        elif c == 302:
            require(depth == 1 and v == "LEADER{", "leader cluster")
            cluster.clear()
            lines.clear()
            depth = 2
        elif c == 304 and depth != 1:  # 304 in the context is literal text.
            require(depth == 2 and v == "LEADER_LINE{" and 90 in cluster, "leader line")
            line.clear()
            depth = 3
        elif c == 305:
            require(depth == 3 and v == "}" and 91 in line and line[91] not in lines,
                    "leader line closure or index")
            lines.add(line[91])
            slots.append({"cluster": cluster[90], "line": line[91], "colour": line.get(92)})
            depth = 2
        elif c == 303:
            require(depth == 2 and v == "}" and lines and cluster[90] not in clusters,
                    "leader cluster closure or index")
            clusters.add(cluster[90])
            depth = 1
        elif c == 301:
            require(depth == 1 and v == "}" and 90 in context and clusters, "leader context closure")
            depth = 0
        elif c in fields[depth]:
            require(c not in scopes[depth] and re.fullmatch(r"[+-]?[0-9]+", str(v).strip()),
                    f"duplicate or invalid leader field {c} at depth {depth}")
            value = int(v)
            index = (depth, c) in ((2, 90), (3, 91))
            require((0 if index else -2**31) <= value < 2**31, "leader integer range")
            scopes[depth][c] = value
        elif c in (91, 92, 93, 102):
            raise ValueError("unexpected field in leader scope")

        # This second sequence is usable ONLY for the paired transition below.
        # Keep the context field's position and every cluster / line index.
        if depth == 1 and c == 90:
            token = (90, None)
        if depth == 3 and c == 92 and 91 in line and i+1 < len(r.tags) and r.tags[i+1] == (305, "}"):
            continue
        review.append(token)
    require(depth <= 0 and clusters, "incomplete leader")
    for c in (91, 92, 171):
        require(c in outer, f"missing AcDbMLeader outer field {c}")
    colours = {"context": context[90], "background": context.get(91),
               "transparency": context.get(92), "context_block": context.get(93),
               "outer_line": outer[91], "outer_text": outer[92], "outer_block": outer.get(93),
               "weight": outer[171], "line_count": len(slots), "branch_slots": slots,
               "branches": [s["colour"] for s in slots if s["colour"] is not None]}
    return tokens, review, colours


def leader_signature(r):
    return _leader_parts(r)[0]


def leader_colours(r):
    return _leader_parts(r)[2]


def _leader_pair(a, b):
    left, first, x = _leader_parts(a)
    right, second, y = _leader_parts(b)
    if x == y:
        return [x, y], same(left, right)
    # Only the observed ByBlock -> ByLayer context change coupled to complete
    # omission on the same lines may pass to human review without an alert.
    byblock = -1056964608
    slots = x["branch_slots"]
    handles = a.all(5)
    observed = (x["context"] == byblock and y["context"] == -1073741824
                and x["outer_line"] == x["outer_text"] == x["outer_block"] == byblock
                and all(s["colour"] == byblock for s in slots)
                and y["branch_slots"] == [s | {"colour": None} for s in slots]
                and len(handles) == 1 and handles == b.all(5) and a.all(330) == b.all(330)
                and same(first, second))
    return [x, y], observed


def semantic(r):
    """Normalise only observed explicit defaults; retain ordered repeated geometry."""
    t = r.kind
    if t == "MULTILEADER":
        return leader_signature(r)
    omit = {5, 330}
    defaults = {}
    extra = []
    if t == "TEXT":
        omit |= {10, 20, 30, 11, 21, 31}
        extra = [anchor(r), r.num(31 if r.integer(72) or r.integer(73) else 30)]
    if t == "MTEXT":
        omit |= {11, 21, 31, 50}
        defaults = {41: 0, 46: 0, 72: 5, 73: 1, 44: 1}
        extra = [orientation(r), r.num(31)]
    if t == "DIMENSION":
        omit |= {2, 42, 50}
        defaults = {73: 0, 74: 0, 75: 0}
        extra = [r.num(50)]
    if t == "LWPOLYLINE":
        defaults = {43: 0}
    if t == "ELLIPSE":
        defaults = {210: 0, 220: 0, 230: 1}
    if t == "HATCH":
        defaults = {450: 0, 451: 0, 452: 0, 453: 0, 460: 0, 461: 0, 462: 0, 470: ""}
    if t == "SPLINE":
        # Control data is evaluated separately, not inferred from equality of fit points.
        omit |= {10, 20, 30, 40, 42, 43, 44, 70, 72, 73, 210, 220, 230}
        extra = [r.integer(70) & 7, r.num(210), r.num(220), r.num(230, 1)]
    # Preserve group sequence inside hatch boundaries, vertices and XDATA.
    entries = defaultdict(list)
    for c, v in r.tags:
        if c in omit:
            continue
        val = typed(c, v)
        if c in defaults and val == defaults[c]:
            continue
        if c in (6, 7):
            val = v.casefold()
        entries[c].append(val)
    ordered = []
    if t in {"HATCH", "LWPOLYLINE"}:
        ordered = [(k, typed(k, v)) for k, v in r.tags if k in (10, 20, 30, 40, 41, 42, 72, 73, 92, 93)]
    return dict(entries), extra, ordered


def spline_check(r):
    """Evaluate a nonrational clamped fit spline at chord-length parameters."""
    fit, control = r.points(11), r.points(10)
    knots, degree = list(map(finite, r.all(40))), r.integer(71)
    info = {"flags": r.integer(70), "fit": fit, "control": control, "knots": knots}
    require(len(fit) == r.integer(74) and len(control) == r.integer(73) and len(knots) == r.integer(72),
            "spline counts")
    if not control:
        return info
    require(not r.all(41) and degree == 3 and len(knots) == len(control)+degree+1
            and knots == sorted(knots), "unsupported spline form")
    lengths = [0.]
    for a, b in zip(fit, fit[1:]):
        lengths.append(lengths[-1]+math.dist(a, b))
    errors = []
    for f, u in zip(fit, lengths):
        u = knots[degree]+(knots[-degree-1]-knots[degree])*u/lengths[-1]
        k = max(i for i in range(degree, len(control)) if knots[i] <= u)
        points = control[k-degree:k+1]
        for step in range(1, degree+1):
            for j in range(degree, step-1, -1):
                i = j+k-degree
                a = (u-knots[i])/(knots[i+degree-step+1]-knots[i])
                points[j] = tuple((1-a)*x+a*y for x, y in zip(points[j-1], points[j]))
        errors.append(math.dist(points[-1], f))
    info["fit_residual_max"] = max(errors)
    return info


def curves(r):
    """Each tuple is a segment (a,b) or circle arc (centre,r,start,sweep), in radians."""
    if r.kind == "LINE":
        yield r.pt(10), r.pt(11)
    elif r.kind in ("ARC", "CIRCLE"):
        start = math.radians(r.num(50))
        sweep = (math.radians(r.num(51))-start) % math.tau if r.kind == "ARC" else math.tau
        yield r.pt(10), r.num(40), start, sweep
    elif r.kind == "LWPOLYLINE":
        vertices = []
        for c, v in r.tags:
            if c == 10:
                vertices.append([finite(v), None, 0])
            elif c in (20, 42):
                vertices[-1][1 if c == 20 else 2] = finite(v)
        require(len(vertices) == r.integer(90), "polyline vertex count")
        if r.integer(70) & 1:
            vertices.append(vertices[0])
        for (x, y, bulge), (u, v, _) in zip(vertices, vertices[1:]):
            if not bulge:
                yield (x, y), (u, v)
            else:
                offset = (1/bulge-bulge)/4
                cx, cy = (x+u)/2-(v-y)*offset, (y+v)/2+(u-x)*offset
                yield (cx, cy), math.hypot(x-cx, y-cy), math.atan2(y-cy, x-cx), 4*math.atan(bulge)


def within_arc(angle, start, sweep):
    return ((angle-start)*math.copysign(1, sweep)+1e-10) % math.tau <= abs(sweep)+2e-10


def incident(p, edge):
    if len(edge) == 2:
        (x, y), (u, v) = edge
        dx, dy = u-x, v-y
        if not (dx or dy):
            return math.dist(p, edge[0]) < EPS
        s = ((p[0]-x)*dx+(p[1]-y)*dy)/(dx*dx+dy*dy)
        return -EPS <= s <= 1+EPS and math.dist(p, (x+s*dx, y+s*dy)) < EPS
    (x, y), radius, start, sweep = edge
    return abs(math.dist(p, (x, y))-radius) < EPS and within_arc(
        math.atan2(p[1]-y, p[0]-x), start, sweep)


def positions(r):
    if r.kind in ("TEXT", "MTEXT"):
        yield anchor(r)
    elif r.kind == "MULTILEADER":
        yield r.pt(12)
        yield from r.points(10)[:-1]  # the final tuple is block scale
    elif r.kind == "HATCH":
        yield from r.points(10)[1:]  # skip OCS elevation
    elif r.kind == "ELLIPSE":
        x, y = r.pt(10)
        u, v = r.pt(11)
        a, b = math.hypot(u, r.num(40)*v), math.hypot(v, r.num(40)*u)
        yield x-a, y-b
        yield x+a, y+b
    elif r.kind == "SPLINE":
        yield from r.points(11)
        yield from r.points(10)
    elif r.kind == "DIMENSION":
        yield from (r.pt(c) for c in (10, 11, 13, 14))
    elif r.kind in {"POINT", "INSERT"}:
        yield r.pt(10)
    else:
        for edge in curves(r):
            if len(edge) == 2:
                yield from edge
            else:
                (x, y), radius, start, sweep = edge
                for angle in [start, start+sweep, 0, math.pi/2, math.pi, 1.5*math.pi]:
                    if within_arc(angle, start, sweep):
                        yield x+radius*math.cos(angle), y+radius*math.sin(angle)


def dstyle(doc, r):
    base = doc.dimstyles[r.get(3).casefold()]
    props = {code: base.get(code, str(default)) for code, default in
             ((40, 1), (41, 0), (42, 0), (44, 0), (78, 0), (140, 0), (144, 1), (147, 0),
              (176, 0), (177, 0), (178, 0), (271, 2), (277, 2), (278, 46),
              (340, ""), (342, ""), (371, -2), (372, -2))}
    if (1000, "DSTYLE") in r.tags:
        i = r.tags.index((1000, "DSTYLE"))+2
        while r.tags[i] != (1002, "}"):
            require(r.tags[i][0] == 1070, "broken DSTYLE")
            key, value = int(r.tags[i][1]), r.tags[i+1][1]
            props[key] = value
            i += 2
    return {k: doc.ids[v] if k in (340, 342) and v else
            (finite(v) if v else "") for k, v in props.items()}


def expected_label(length, style):
    value = length*style[144]
    if style[277] == 4:
        # These captures use inches with no fractional part and both zero fields shown.
        require(abs(value-round(value)) < EPS and style[78] == 0, "unsupported architectural fraction")
        feet, inches = divmod(round(value), 12)
        return f"{feet}'-{inches}\""
    require(style[277] == 2, "unsupported dimension units")
    formatted = f"{value:.{int(style[271])}f}"
    if style[78] % 16 >= 8 and "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted.replace(".", chr(int(style[278])))


def dimension(doc, r, edges):
    require(r.integer(70) & 15 == 0, "expected rotated linear dimension")
    a, b, base = r.pt(13), r.pt(14), r.pt(10)
    theta = math.radians(r.num(50))
    axis = math.cos(theta), math.sin(theta)
    def project(p):
        along = sum((x-y)*z for x, y, z in zip(p, base, axis))
        return tuple(x+along*y for x, y in zip(base, axis))
    tips = [project(a), project(b)]
    distance = math.dist(*tips)
    block = doc.blocks[r.get(2)]
    style = dstyle(doc, r)
    expected = expected_label(distance, style)
    labels = [p for p in block if p.kind == "MTEXT"]
    arrows = [p for p in block if p.kind == "INSERT"]
    # Tiny x residuals on vertical dimensions can reverse a lexicographic
    # sort. Check exactly the two possible bijections at the original EPS.
    locations = [p.pt(10) for p in arrows]
    checks = {
        "witness_1": any(incident(a, edge) for edge in edges),
        "witness_2": any(incident(b, edge) for edge in edges),
        "automatic_label": r.get(1) in ("", "<>"),
        "value_42": not r.all(42) or r.num(42) == -1 or same(distance, r.num(42)),
        "cache_text": [content(p) for p in labels] == [expected],
        "cache_tips": same(tips, locations) or same(tips, locations[::-1]),
        "cache_height": len(labels) == 1 and same(labels[0].num(40), style[140]*style[40]),
        "cache_alignment": len(labels) == 1 and same(anchor(labels[0]), r.pt(11)),
        "cache_direction": len(labels) == 1 and same(orientation(labels[0]), r.num(50)),
        "arrow_blocks": all(doc.blocks.get(q.get(2)) for q in arrows),
    }
    return {"block": r.get(2), "value42": r.get(42, None), "start": a, "end": b, "base": base,
            "text_position": r.pt(11), "angle": r.num(50), "model_length": distance,
            "length_mm": distance*doc.unit, "expected": expected, "display": [content(p) for p in labels],
            "style": style, "tips": tips, "alerts": [k for k,v in checks.items() if not v]}


def extent(points):
    x, y = zip(*points)
    return [min(x), min(y), max(x), max(y)]


def inside(inner, outer, tol=PAPER):
    return all(lo-tol <= a <= b <= hi+tol for lo, hi, a, b in
               zip(outer[:2], outer[2:], inner[:2], inner[2:]))


def project(point, page):
    vp, centre, factor = page["viewport_mm"], page["target"], page["mm_per_model"]
    return tuple((vp[i]+vp[i+2])/2+(point[i]-centre[i])*factor for i in range(2))


def layout(doc, sheet):
    names = [n for n in ("SATURNCAD_SHEET", "OMNICAD_SHEET") if n in doc.layouts]
    require(len(names) == 1, "missing or ambiguous layout")
    layout_rec = doc.layouts[names[0]]
    info = layout_rec.sub("AcDbLayout")
    owner = doc.owners[info.get(330)]
    require(owner.get(340) == layout_rec.get(5), "broken layout owner")
    page = doc.paper[owner.get(2)]
    frames = [r for r in page if r.kind == "LWPOLYLINE"]
    views = [r for r in page if r.kind == "VIEWPORT" and r.integer(69) != 1]
    require(len(views) == 1 and len(frames) == 1, "unsupported paper inventory")
    frame, v = frames[0], views[0]
    u = {0: 25.4, 1: 1.0}[layout_rec.integer(72)]
    w, h = layout_rec.num(44), layout_rec.num(45)
    margins = [layout_rec.num(c) for c in (40, 41, 42, 43)]
    printable = [margins[0], margins[1], w-margins[2], h-margins[3]]
    x, y = v.pt(10)
    a, b = v.num(40)/2, v.num(41)/2
    area = [z*u for z in (x-a, y-b, x+a, y+b)]
    pt = [(x*u, y*u) for x, y in frame.points(10)]
    box = extent(pt)
    frame_target = [sheet["left_margin"], sheet["edge_margin"],
                    sheet["size_mm"][0]-sheet["edge_margin"], sheet["size_mm"][1]-sheet["edge_margin"]]
    ratio = v.num(45)*doc.unit/(v.num(41)*u)
    page_info = {
        "names": sorted(doc.layouts), "owner": owner.get(2), "tab": info.integer(71),
        "paper_mm": [w, h], "unit_mm": u, "printable_mm": printable, "frame_mm": box,
        "viewport_mm": area, "target": v.pt(12), "view_height": v.num(45),
        "denominator": ratio, "mm_per_model": doc.unit/ratio, "viewport_id": v.integer(69),
        "status": v.integer(68), "flags": v.integer(90), "plot_flags": layout_rec.integer(70),
        "plot_147": layout_rec.num(147), "plot_units_ratio": [layout_rec.num(142), layout_rec.num(143)],
        "plot_table": layout_rec.get(7), "media": layout_rec.get(4),
        "paper_inventory": dict(Counter(r.kind for r in page)),
        "frame_pen": doc.appearance(frame), "plot_type": layout_rec.integer(74),
    }
    positions_mm = {}
    for key, ent in doc.model.items():
        pts = list(positions(ent))
        if ent.kind == "DIMENSION":
            for part in doc.blocks[ent.get(2)]:
                pts.extend(positions(part))
        require(pts, "no geometry for "+key)
        positions_mm[key] = extent(project(p, page_info) for p in pts)
    bounds = extent((p[i], p[i+1]) for p in positions_mm.values() for i in (0, 2))
    page_info["model_control_bounds_mm"] = bounds
    page_info["outside"] = [k for k, p in positions_mm.items() if not inside(p, area)]
    checks = {
        "owner": owner.get(2).lower() == "*paper_space" and doc.header["TILEMODE"] == "0",
        "paper_entities": page_info["paper_inventory"] == {"VIEWPORT": 2, "LWPOLYLINE": 1},
        "paper_size": same([w, h], sheet["size_mm"], PAPER),
        "units": u == (25.4 if sheet.get("paper_units") == "in" else 1.0),
        "plot": layout_rec.integer(73) == 0 and layout_rec.integer(74) == 5 and
                same((layout_rec.num(46), layout_rec.num(47)), (0, 0)) and same(layout_rec.num(142), layout_rec.num(143)),
        "paper_limits": inside(box, printable) and inside(area, box),
        "frame": same(box, frame_target, PAPER) and frame.integer(70) & 1 and len(pt) == 4 and
                 all((same(x, u) != same(y, v)) for (x,y),(u,v) in zip(pt,pt[1:]+pt[:1]))
                 and not frame.all(42) and page_info["frame_pen"]["visible"] and page_info["frame_pen"]["plot"],
        "view_direction": same((v.num(16), v.num(26), v.num(36)), (0,0,1)) and
                          same((v.num(17),v.num(27),v.num(37),v.num(51)), (0,0,0,0)),
        "view_scale": same(ratio, sheet["scale_denominator"]) and same(v.pt(12), sheet["view_center"]),
        "view_visible": v.integer(68) > 0 and v.integer(90) & 16384 and
                        not (v.integer(90) & (1|65536|131072)) and not v.all(331) and not v.all(340),
        "nonplot_view_border": not doc.appearance(v)["plot"],
        "geometry_in_view": not page_info["outside"],
    }
    page_info["alerts"] = [k for k, valid in checks.items() if not valid]
    return page_info


def compare(w, r, sheet):
    result = {"alerts": [], "observations": {}, "entities": {}, "dimensions": {}, "text": {},
              "layers": {}, "styles": {}, "raw_tag_counts": {}, "leaders": {}}
    review = result["leader_colour_review"] = {"requires_review": False, "context_changes": [],
                                              "branch_omissions": []}
    alerts, observations = result["alerts"], result["observations"]
    def verify(name, ok):
        if not ok:
            alerts.append(name)
    def note(name, identity):
        observations.setdefault(name, []).append(identity)

    result["missing"] = sorted(w.model.keys()-r.model.keys())
    result["added"] = sorted(r.model.keys()-w.model.keys())
    verify("entity_set", not result["missing"] and not result["added"])
    result["counts"] = [dict(Counter(e.kind for e in d.model.values())) for d in (w, r)]
    result["order_equal"] = list(w.model) == list(r.model)
    if not result["order_equal"]:
        note("record_order_changed", "model")
    result["headers"] = [{k: d.header.get(k) for k in
                          ("INSUNITS", "MEASUREMENT", "TILEMODE", "LTSCALE", "PSLTSCALE",
                           "DIMASSOC", "PSTYLEMODE", "LWDISPLAY")} for d in (w, r)]
    verify("header", result["headers"][0] == result["headers"][1])
    pages = result["layout"] = [layout(d, sheet) for d in (w, r)]
    for label, page in zip(("working", "readback"), pages):
        alerts.extend(label+":layout:"+a for a in page["alerts"])
    for field in pages[0]:
        if not same(pages[0][field], pages[1][field]):
            if field in {"names", "viewport_mm", "target", "frame_mm", "frame_pen", "status",
                         "paper_inventory", "denominator", "unit_mm", "plot_units_ratio", "flags"}:
                alerts.append("layout_change:"+field)
            else:
                note("layout_changes", field)

    for label in sorted(w.layers.keys() | r.layers.keys()):
        pair = []
        for d in (w, r):
            if label not in d.layers:
                pair.append(None)
                continue
            layer = d.layers[label]
            line = d.ltypes[layer.get(6).casefold()]
            pair.append({"aci": layer.integer(62), "weight_001mm": layer.integer(370, -3),
                         "rgb": layer.get(420), "plot": layer.integer(290, 1), "flags": layer.integer(70),
                         "linetype": layer.get(6).upper(), "pattern": list(map(finite, line.all(49))),
                         "period": line.num(40)})
        result["layers"][label] = pair
        if pair[0] is None:
            note("added_layer", label)
        else:
            verify("layer:"+label, same(*pair))
    for name in sorted(w.styles):
        if name not in r.styles:
            alerts.append("missing_text_style:"+name)
            continue
        pair = [d.styles[name] for d in (w,r)]
        result["styles"][name] = [{k: s.get(k) for k in (3,4,40,41,50,71,1000)} for s in pair]
        verify("font:"+name, same(*[(s.get(3).casefold(), s.get(4).casefold(),
                                     s.num(40), s.num(41,1), s.num(50), s.integer(71)) for s in pair]))

    edges = [[seg for ent in d.model.values() for seg in curves(ent)] for d in (w,r)]
    group_changes = Counter()
    for key, a in w.model.items():
        if key not in r.model:
            continue
        b = r.model[key]
        raw = raw_delta(a, b)
        group_changes.update(f"{a.kind}.{k}" for k in raw)
        row = result["entities"][key] = {"types": [a.kind,b.kind], "handles": [a.get(5),b.get(5)],
                                        "delta": raw, "pens": [w.appearance(a),r.appearance(b)]}
        verify("entity_type:"+key, a.kind == b.kind and a.kind in SUPPORTED)
        if a.kind != b.kind:
            continue
        verify("appearance:"+key, same(*row["pens"]) and
               all(p["visible"] and p["plot"] for p in row["pens"]))
        if a.kind == "MULTILEADER":
            try:
                pair, row["core_equal"] = _leader_pair(a, b)
            except ValueError as exc:
                row["core_equal"] = False
                row["leader_parse_error"] = str(exc)
                review["requires_review"] = True
                alerts.append("unexplained_leader_colour:"+key)
            else:
                result["leaders"][key] = pair
                before, after = pair
                if before != after:
                    note("leader_colour_fields_changed", key)
                    review["requires_review"] = True
                    verify("unexplained_leader_colour:"+key, row["core_equal"])
                    if before["context"] != after["context"]:
                        review["context_changes"].append(key)
                    omitted = {(s["cluster"], s["line"]) for s in after["branch_slots"]
                               if s["colour"] is None}
                    for slot in before["branch_slots"]:
                        if slot["colour"] is not None and (slot["cluster"], slot["line"]) in omitted:
                            review["branch_omissions"].append({"id": key, "cluster": slot["cluster"],
                                "line": slot["line"], "working": slot["colour"], "readback": None})
        else:
            row["core_equal"] = same(semantic(a), semantic(b))
        verify("definition:"+key, row["core_equal"])
        if a.kind in {"TEXT", "MTEXT", "MULTILEADER"}:
            result["text"][key] = [{"value": content(e), "anchor": e.pt(12) if e.kind=="MULTILEADER"
                                     else anchor(e), "height": e.num(41 if e.kind=="MULTILEADER" else 40)}
                                    for e in (a,b)]
            verify("text:"+key, same(*result["text"][key]))
        if a.kind == "TEXT":
            if not same(a.pt(10), b.pt(10)) and same(anchor(a),anchor(b)):
                note("computed_text_origin", key)
            if a.all(11) and not b.all(11) and not b.integer(72) and not b.integer(73):
                note("unused_alignment_point_removed", key)
        if a.kind == "SPLINE":
            pair = row["spline"] = [spline_check(e) for e in (a,b)]
            if not same(*pair):
                note("spline_representation", key)
                verify("spline_fit:"+key, not pair[0]["control"] and
                       pair[1].get("fit_residual_max", float("inf")) < EPS)
        if a.kind == "DIMENSION":
            pair = [dimension(d,e,segments) for d,e,segments in zip((w,r),(a,b),edges)]
            row_dim = result["dimensions"][key] = {"working":pair[0], "readback":pair[1]}
            for side, detail in zip(("working","readback"), pair):
                alerts.extend(side+":"+key+":"+tag for tag in detail["alerts"])
            for field in pair[0]:
                if not same(pair[0][field],pair[1][field]):
                    if field in ("block","value42"):
                        note("dimension_"+field, key)
                    else:
                        alerts.append("dimension_change:"+key+":"+field)
            ca, cb = w.blocks[a.get(2)], r.blocks[b.get(2)]
            row_dim["cache_delta"] = [raw_delta(x,y) for x,y in zip(ca,cb)]
            verify("cache_count:"+key, len(ca)==len(cb))
            for j, (x,y) in enumerate(zip(ca,cb)):
                # Block transparency: route an implicit value and explicit ByBlock
                # through the same visible parent, retaining both raw values above.
                def cache(e):
                    return semantic(Record([(c,v) for c,v in e.tags if c!=440 or int(v)!=16777216]))
                verify(f"cache:{key}:{j}", same(cache(x),cache(y)))
                if x.kind == y.kind == "INSERT":
                    verify("symbol:"+key, same([semantic(t) for t in w.blocks[x.get(2)]],
                                               [semantic(t) for t in r.blocks[y.get(2)]]))
    result["raw_tag_counts"] = dict(group_changes)
    return result


def read_stream(obj):
    header, payload = obj.split(b"stream\n", 1)
    size = int(re.search(rb"/Length\s+(\d+)", header)[1])
    data = payload[:size]
    require(payload[size:].lstrip().startswith(b"endstream"), "PDF stream length")
    if b"/FlateDecode" in header:
        decoder = zlib.decompressobj()
        data = decoder.decompress(data, 8_000_000)
        require(decoder.eof, "truncated or oversized plot stream")
    return data


def glyph_reader(font):
    """Read only embedded TrueType metrics. Do not install or execute fonts."""
    tables = {}
    for i in range(struct.unpack_from(">H", font, 4)[0]):
        name, _, offset, length = struct.unpack_from(">4sIII", font, 12+16*i)
        tables[name] = font[offset:offset+length]
    head = tables[b"head"]
    em = struct.unpack_from(">H", head, 18)[0]
    long_loc = struct.unpack_from(">h", head, 50)[0]

    def glyph(index):
        if long_loc:
            a, b = struct.unpack_from(">II", tables[b"loca"], index*4)
        else:
            a, b = (v*2 for v in struct.unpack_from(">HH", tables[b"loca"], index*2))
        if a == b:
            return None
        return tuple(v/em for v in struct.unpack_from(">hhhh", tables[b"glyf"], a+2))
    return glyph


def plot_data(blob):
    """One-page CAD plots only. Reject other content grammars instead of guessing."""
    objs = dict(re.findall(rb"(?ms)^(\d+) 0 obj\b(.*?)^endobj", blob))
    pages = [obj for obj in objs.values() if re.search(rb"/Type\s*/Page\b", obj)]
    require(len(pages)==1, "expected one plot page")
    page = pages[0]
    content_ids = re.search(rb"/Contents\s*\[([^]]+)\]", page)[1]
    data = b"\n".join(read_stream(objs[x]) for x in re.findall(rb"(\d+) 0 R", content_ids))
    fonts = [v for v in objs.values() if b"/ToUnicode " in v and b"/Identity-H" in v]
    require(len(fonts)==1 and b"/CIDToGIDMap " not in fonts[0], "unsupported font mapping")
    font = fonts[0]
    cmap = read_stream(objs[re.search(rb"/ToUnicode (\d+) 0 R", font)[1]])
    charmap = {int(k,16): bytes.fromhex(v.decode()).decode("utf-16-be")
               for k,v in re.findall(rb"<(\w{4})>\s+<(\w{4})>", cmap.split(b"endcodespacerange")[-1])}
    widths = objs[re.search(rb"/W (\d+) 0 R", font)[1]]
    advances = {int(k): int(v)/1000 for k,v in re.findall(rb"(\d+)\s+\[(\d+)\]", widths)}
    descriptor = next(v for v in objs.values() if b"/FontFile2 " in v)
    metric = glyph_reader(read_stream(objs[re.search(rb"/FontFile2 (\d+) 0 R", descriptor)[1]]))
    layers = {k.decode(): re.search(rb"/Name \(([^)]+)\)", objs[v])[1].decode("ascii")
              for k,v in re.findall(rb"/oc(\d+) (\d+) 0 R", page)}
    if not layers:
        layers = {k.decode(): re.search(rb"/Name \(([^)]+)\)", objs[v])[1].decode("ascii")
                  for k,v in re.findall(rb"/oc(\d+) (\d+) 0 R", blob)}
    require(data.count(b" cm")==1 and b" TJ" not in data and b"0.12 0 0 0.12 0 0 cm" in data,
            "unsupported PDF placement")
    mm = 0.12*25.4/72
    def paper(field):
        match = re.search(rb"/"+field+rb"\s*\[([^]]+)\]",page)
        return [finite(q)*25.4/72 for q in match[1].split()] if match else None

    strokes, texts, clips, stack, path, triangles = [], [], [], [], [], []
    layer, pen, height, matrix = None, None, None, None
    source = data.decode("ascii")
    # OCG membership is marked content, independent of q/Q graphics state.
    tokens = re.compile(r"/OC /oc\d+ BDC|\bEMC\b|/F1 [\d.]+ Tf|(?:[-.\d]+ ){6}Tm|"
                        r"<[a-fA-F0-9]+> Tj|(?:[-.\d]+ ){2}[ml]\b|\b[\d.]+ w\b|"
                        r"(?<!\S)(?:q|Q|W|S|s|b|h|n|c|f)\b")
    for token in tokens.finditer(source):
        op = token.group().split()
        cmd = op[-1]
        if cmd == "BDC":
            layer = layers[op[1][3:]]
        elif cmd == "EMC":
            layer = None
        elif cmd == "q":
            stack.append(pen)
        elif cmd == "Q":
            pen = stack.pop()
        elif cmd == "w":
            pen = finite(op[0])*mm
        elif cmd == "Tf":
            height = finite(op[1])
        elif cmd == "Tm":
            matrix = list(map(finite, op[:6]))
        elif cmd == "Tj":
            codes = op[0][1:-1]
            require(len(codes) % 4 == 0, "partial glyph id")
            ids = [int(codes[k:k+4],16) for k in range(0,len(codes),4)]
            a,b,c,d,x,y = matrix
            ink, advance = [], 0
            for idx in ids:
                bounds = metric(idx)
                if bounds:
                    for u in (bounds[0],bounds[2]):
                        for v in (bounds[1],bounds[3]):
                            ink.append(((x+height*(a*(advance+u)+c*v))*mm,
                                        (y+height*(b*(advance+u)+d*v))*mm))
                else:
                    require(charmap[idx].isspace(), "missing embedded glyph")
                advance += advances[idx]
            texts.append({"value":"".join(charmap[j] for j in ids), "ocg":layer, "origin_mm":(x*mm,y*mm),
                          "angle":math.degrees(math.atan2(b, a)) % 360, "ink_mm":extent(ink)})
            matrix = None
        elif cmd in ("m", "l"):
            point = finite(op[0])*mm, finite(op[1])*mm
            if cmd == "m":
                path = [point]
            elif path:
                path.append(point)
        elif cmd == "W" and path:
            clips.append(extent(path))
        elif cmd in ("S","s"):
            strokes.extend((layer,pen,u,v) for u,v in zip(path,path[1:]))
            path = []
        elif cmd in ("b", "n", "c", "f"):
            if cmd == "b" and len(path) == 3:
                triangles.append((layer, path[1]))
            path = []
    require(len(texts)==source.count(" Tj") and not stack and clips, "incomplete plot parse")
    frame = [p for name,_,a,b in strokes if name in ("_SATURNCAD_FRAME","_OMNICAD_FRAME") for p in (a,b)]
    pen_set = defaultdict(set)
    for name, width, _, _ in strokes:
        if name and width is not None:
            pen_set[name].add(round(width,6))
    loops = []
    for loop in re.findall(r"(?:[-0-9.]+ ){2}m\s+(?:(?:[-0-9.]+ ){6}c\s+){4}S", source):
        xy = [finite(n)*mm for n in re.findall(r"[-0-9.]+",loop)]
        knots = list(zip(xy[::6],xy[1::6]))
        if same(knots[0], knots[-1], .12):
            loops.append(extent(knots))
    return {"media_mm":paper(b"MediaBox"), "crop_mm":paper(b"CropBox"), "clip_mm":clips[0],
            "triangles":triangles,
            "four_cubic_loops":loops, "disabled_ocg":re.findall(r"/OFF\s*\[([^]]*)\]",blob.decode("latin1")),
            "frame_mm":extent(frame), "text":texts, "content_sha256":digest(data),
            "straight_pens_mm":{k:sorted(v) for k,v in pen_set.items()},
            "rgb_operators":sorted(set(re.findall(r"[\d.]+ [\d.]+ [\d.]+ (?:rg|RG)\b",source)))}, strokes


def projected_primitives(measured, doc, page, strokes):
    """Match simple line endpoints and the extrema of four-arc closed PDF paths."""
    counts = Counter()
    missing = []
    loops = list(measured.pop("four_cubic_loops"))
    triangles = measured.pop("triangles")
    for key, e in doc.model.items():
        if e.kind == "LINE":
            a,b = (project(e.pt(c),page) for c in (10,11))
            candidates = [(u,v) for name,_,u,v in strokes if name == e.get(8)]
            if any(same((a,b),pair,.12) or same((b,a),pair,.12) for pair in candidates):
                counts["full_lines"] += 1
            elif doc.appearance(e)["linetype"] == "CENTER" and all(
                    any(same(point,end,.12) for pair in candidates for end in pair) for point in (a,b)):
                counts["centreline_endpoints_only"] += 1
            else:
                missing.append(key)
        elif e.kind == "MULTILEADER":
            for i, tag in enumerate(e.tags):
                if tag != (304, "LEADER_LINE{"):
                    continue
                tip = project(Record(e.tags[i+1:]).pt(10), page)
                index = next((j for j,(name,p) in enumerate(triangles)
                              if name == e.get(8) and same(tip,p,.12)), None)
                if index is None:
                    missing.append(key)
                else:
                    triangles.pop(index)
                    counts["leader_tips"] += 1
        elif e.kind in {"CIRCLE","ELLIPSE"}:
            box = extent(project(p,page) for p in positions(e))
            index = next((j for j,loop in enumerate(loops) if same(box,loop,.12)), None)
            if index is not None:
                loops.pop(index)
                counts[e.kind] += 1
            else:
                missing.append(key)
    return {"matched":dict(counts),"unmatched":missing,"unused_loops":loops}


def plot_check(blob, doc, page):
    measured, strokes = plot_data(blob)
    alerts, expected = [], []
    measured["projected"] = projected_primitives(measured,doc,page,strokes)
    if measured["projected"]["unmatched"]:
        alerts.append("plot_primitive_unmatched")
    if measured["disabled_ocg"] != [""]:
        alerts.append("ocg_visibility_review")
    for r in doc.model.values():
        if r.kind in ("TEXT", "MULTILEADER", "MTEXT"):
            expected.extend(content(r).split(r"\P"))
        if r.kind == "DIMENSION":
            expected += [content(e) for e in doc.blocks[r.get(2)] if e.kind=="MTEXT"]
    actual = Counter(e["value"] for e in measured["text"])
    measured["missing"] = dict(Counter(expected)-actual)
    measured["extra"] = dict(actual-Counter(expected))
    if measured["missing"] or measured["extra"]:
        alerts.append("plot_text_inventory")
    if not same(measured["clip_mm"], page["viewport_mm"], .12):
        alerts.append("plot_clip")
    if not same(measured["frame_mm"], page["frame_mm"], .12):
        alerts.append("plot_frame")
    if not inside(measured["frame_mm"], measured["crop_mm"] or measured["media_mm"]):
        alerts.append("frame_crop")
    if not same(measured["media_mm"], [0,0,*page["paper_mm"]], .36):
        alerts.append("plot_paper")
    measured["trace_widths"] = {}
    for layer, widths in measured["straight_pens_mm"].items():
        if layer == "0":  # anonymous dimension graphics inherit the parent stroke
            continue
        expected_pen = doc.layers[layer.casefold()].integer(370)/100
        delta = max(abs(width-expected_pen) for width in widths)
        measured["trace_widths"][layer] = {"dxf_mm":expected_pen, "max_delta_mm":delta}
        if expected_pen > 0 and delta > .022:
            alerts.append("plot_weight:"+layer)

    # Use nearest independently plotted glyphs and two-end correspondence of
    # measured dimension strokes. One segment cannot satisfy two cache records.
    details, available = {}, list(strokes)
    texts = measured["text"]
    used = set()
    for entry in texts:
        if not inside(entry["ink_mm"], measured["clip_mm"]):
            alerts.append("ink_outside_clip:"+entry["value"])
    measured["text_box_intersections"] = []
    for i, e in enumerate(texts):
        a = e["ink_mm"]
        for other in texts[i+1:]:
            b = other["ink_mm"]
            if all(min(a[k+2], b[k+2]) > max(a[k], b[k]) for k in (0,1)):
                measured["text_box_intersections"].append([e["value"], other["value"]])
    for key,r in doc.model.items():
        if r.kind != "DIMENSION":
            continue
        expected_point = project(r.pt(11), page)
        parts = doc.blocks[r.get(2)]
        value = next(content(e) for e in parts if e.kind=="MTEXT")
        candidates = []
        for i, text in enumerate(texts):
            if i in used or text["value"] != value:
                continue
            x,y,X,Y = text["ink_mm"]
            candidates.append((math.dist(expected_point, ((x+X)/2, (y+Y)/2)), i))
        info = details[key] = {"expected":value, "text_target_mm":expected_point,
                               "parent_layer":r.get(8), "lines":[]}
        if not candidates:
            alerts.append("plot_label_missing:"+key)
        else:
            distance, idx = min(candidates)
            used.add(idx)
            info.update(text_index=idx, text_ocg=texts[idx]["ocg"], ink_centre_offset_mm=distance)
            if distance > 1 or not same(r.num(50),texts[idx]["angle"]):
                alerts.append("plot_label_position:"+key)
        for line in (e for e in parts if e.kind=="LINE"):
            a,b = [project(line.pt(c),page) for c in (10,11)]
            matches = []
            for j, (layer,width,u,v) in enumerate(available):
                delta = min(max(math.dist(a,u),math.dist(b,v)),max(math.dist(a,v),math.dist(b,u)))
                if delta <= .12:
                    matches.append((delta,j))
            evidence = {"from_mm":a, "to_mm":b}
            if matches:
                delta,j = min(matches)
                layer,width,_,_ = available.pop(j)
                evidence.update(ocg=layer, pen_mm=width, max_endpoint_delta_mm=delta)
                if abs(width-doc.appearance(r)["weight_001mm"]/100) > .022:
                    alerts.append("plot_dimension_weight:"+key)
            else:
                alerts.append("unmatched_plot_stroke:"+key)
            info["lines"].append(evidence)
    measured["dimensions"], measured["alerts"] = details, alerts
    origins = measured["text_origin_errors_mm"] = {}
    for key, entity in doc.model.items():
        if entity.kind != "TEXT":
            continue
        # AutoCAD writes the computed baseline to group 10 of aligned TEXT.
        # The corresponding PDF Tm origin can be checked without a local font.
        point = project(entity.pt(10),page)
        options = [(math.dist(point,t["origin_mm"]),i) for i,t in enumerate(texts)
                   if i not in used and t["value"] == content(entity) and t["ocg"] == entity.get(8)]
        if not options:
            alerts.append("plot_text_unmatched:"+key)
            continue
        error, index = min(options)
        used.add(index)
        origins[key] = error
        if error > .12 or not same(orientation(entity), texts[index]["angle"]):
            alerts.append("plot_text_transform:"+key)
    return measured


def raw_plot_evidence(raw, repaired):
    markers = lambda b: [m.decode() for m in re.findall(rb"/PageMode\s*/(\w+)",b)]
    token = b"/PageMode /UseOutlines"
    return {"original_sha256":digest(raw), "derived_sha256":digest(repaired),
            "original_modes":markers(raw), "derived_modes":markers(repaired),
            "duplicate_original":len(markers(raw))>1,
            "only_blank_second_mode":token in raw and raw.replace(token,b" "*len(token),1)==repaired}


def check_path(path):
    """Reject links and junctions before crossing a capture directory boundary."""
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and
            not (getattr(info, "st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            "linked input or output refused")
    return path


def directory(path, *, missing_ok=False):
    """Inspect local path components without resolving a link or junction."""
    path = Path(path)
    require(not str(path).replace("\\", "/").startswith("//") and
            not (path.drive and not path.is_absolute()) and ".." not in path.parts,
            "expected a local directory without parent traversal")
    if path.is_relative_to(Path.cwd()):
        path = path.relative_to(Path.cwd())
    for parent in (*reversed(path.parents), path):
        try:
            check_path(parent)
        except FileNotFoundError:
            if missing_ok:
                break
            raise
        require(parent.is_dir(), "not a directory: "+str(parent))
    return path


def capture(case, snapshot_root=None):
    require(case in CASES, "unknown capture")
    source = directory(ROOT if snapshot_root is None else snapshot_root)
    root = check_path(source/f"com-{case}-01")
    out, state = check_path(root/"out"), check_path(root/"state")
    requests = list(state.glob("*.request.json"))
    require(len(requests)==1, "ambiguous request record")
    files = {}
    def load(path):
        data = check_path(path).read_bytes()
        files[path.relative_to(root).as_posix()] = digest(data)
        return data
    def read_json(path):
        return json.loads(load(path).decode("utf-8-sig"))

    req = read_json(requests[0])
    incoming, returned = load(out/"working.dxf"), load(out/"readback.dxf")
    before = digest(incoming)
    seed = None
    if case != "office":
        values = read_json(root/"input-hashes.json")
        hashes = [val for name,val in values.items() if name.lower().endswith(".dxf")]
        require(len(hashes)==1, "ambiguous seed hash")
        seed = hashes[0]
    w,r = Drawing(incoming), Drawing(returned)
    result = compare(w,r,req["sheet"])
    result["case"] = case
    result["provenance"] = {"recorded_seed_hash":seed,
                            "request_source_hash":req["source_sha256"],
                            "working_matches_request":before == req["source_sha256"],
                            "working_matches_seed":None if seed is None else seed == before}
    if before != req["source_sha256"] or (seed is not None and seed != before):
        result["alerts"].append("source_fingerprint")
    if not same(w.unit, req["model_unit_mm"]):
        result["alerts"].append("source_unit")

    raw, sheet, again, repaired = [load(out/(name+".pdf")) for name in
                                   ("raw-plot","sheet","independent","independent-repaired")]
    copies = [raw_plot_evidence(raw,sheet),raw_plot_evidence(again,repaired)]
    result["original_plot_pairs"] = copies
    result["original_failures"] = []
    for name, change in zip(("raw-plot","independent"), copies):
        if change["duplicate_original"]:
            result["original_failures"].append(name+":duplicate_PageMode")
        if not change["only_blank_second_mode"] or change["derived_modes"] != ["UseOC"]:
            result["alerts"].append(name+":unexplained_repair")
    result["plot"] = plot_check(raw,r,result["layout"][1])
    result["alerts"].extend(result["plot"]["alerts"])
    result["second_plot"] = plot_check(again,r,result["layout"][1])
    result["alerts"].extend("second:"+x for x in result["second_plot"]["alerts"])
    result["same_plotted_content"] = result["plot"]["content_sha256"] == result["second_plot"]["content_sha256"]
    if not result["same_plotted_content"]:
        result["alerts"].append("replot_content_changed")
    # Reports are read last, solely to identify which historical checks were recorded.
    old = read_json(out/"report.json")
    oqa = read_json(root/"oqa.json")
    result["historical_context"] = {
        "checks_clear":old["trace"]["checks_clear"],
        "candidate_ready":old["trace"]["candidate_ready"],
        "release_ready_by_manifest":old["trace"]["release_ready_by_manifest"],
        "oqa_states":dict(Counter(t["state"] for t in oqa["rows"])),
        "unverified":[t["check"] for t in oqa["rows"] if t["state"]=="unverified"],
        "readback_hash_matches":digest(returned)==old["trace"]["artifacts_sha256"]["dxf"],
    }
    if not result["historical_context"]["readback_hash_matches"]:
        result["alerts"].append("readback_fingerprint")
    result["input_sha256"] = files
    for name, original in files.items():
        require(digest(check_path(root/name).read_bytes())==original, "input changed during measurement")
    return result


def summary(result):
    plot = result["plot"]
    review = result["leader_colour_review"]
    dims = plot["dimensions"]
    lines = [line for detail in dims.values() for line in detail["lines"]]
    return {"case":result["case"], "types":result["counts"], "missing":result["missing"],
            "added":result["added"], "measurements":len(dims), "text_runs":len(plot["text"]),
            "clip_mm":plot["clip_mm"], "pen_mm":plot["straight_pens_mm"],
            "plot_primitives":plot["projected"], "observations":{k:len(v) for k,v in result["observations"].items()},
            "dimension_text_ocg":dict(Counter(e.get("text_ocg","?") for e in dims.values())),
            "dimension_stroke_ocg":dict(Counter(e.get("ocg","?") for e in lines)),
            "split_ocg":sum(any(s.get("ocg")!=d.get("text_ocg") for s in d["lines"]) for d in dims.values()),
            "max_text_baseline_deviation_mm":max(plot["text_origin_errors_mm"].values(),default=None),
            "max_endpoint_deviation_mm":max((x.get("max_endpoint_delta_mm",0) for x in lines), default=None),
            "max_label_centre_offset_mm":max((d.get("ink_centre_offset_mm",0) for d in dims.values()),default=None),
            "same_plotted_content":result["same_plotted_content"],
            "leader_colour_review":{"requires_review":review["requires_review"],
                                    "context_changes":len(review["context_changes"]),
                                    "branch_omissions":len(review["branch_omissions"])},
            "original_failures":result["original_failures"], "alerts":result["alerts"]}


def write_new(path, obj):
    with path.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(obj,fp,ensure_ascii=False,indent=2,allow_nan=False)
        fp.write("\n")


def destination(run, snapshot_root=None, output_root=None):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,48}",run), "expected a new run name")
    source = directory(ROOT if snapshot_root is None else snapshot_root)
    folder = ROOT/OUTPUT if output_root is None else Path(output_root)
    folder = directory(folder, missing_ok=True)
    target = folder/run
    if snapshot_root is not None or output_root is not None:
        require(not target.absolute().is_relative_to(source.absolute()) and
                not source.absolute().is_relative_to(target.absolute()),
                "new results must be separate from the snapshot; specify --output-root")
    folder.mkdir(parents=True, exist_ok=True)
    check_path(folder)
    target.mkdir()
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线复验既有的六份 COM 导出包，保留原始异常。")
    parser.add_argument("--run",required=True,help="仅在独立证据目录中新建同名子目录")
    parser.add_argument("--snapshot-root", "--input-root", type=Path,
                        help="只读快照目录，直接包含六个 com-*-01 包")
    parser.add_argument("--output-root", type=Path, help="新结果的父目录，最终目录为该目录下的 run 名")
    args = parser.parse_args(argv)
    try:
        path = destination(args.run, args.snapshot_root, args.output_root)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    totals = []
    for case in CASES:
        try:
            evidence = capture(case, args.snapshot_root)
            row = summary(evidence)
        except (ValueError, IndexError, KeyError, OSError, TypeError, AttributeError,
                StopIteration, ArithmeticError, struct.error, zlib.error) as exc:
            row = evidence = {"case":case,"alerts":[type(exc).__name__+": "+str(exc)],"original_failures":[]}
        write_new(path/(case+".json"),evidence)
        totals.append(row)
        print(case, "原始异常",len(row["original_failures"]), "复验告警",len(row["alerts"]),
              "数字与线段分层的尺寸", row.get("split_ocg","未测"))
        if row.get("leader_colour_review", {}).get("requires_review"):
            review = row["leader_colour_review"]
            print(case, "引线颜色需复核，上下文变化", review["context_changes"],
                  "分支颜色原始省略", review["branch_omissions"])
    write_new(path/"summary.json",totals)
    print("保留原始异常，不作签认。证据目录",path)
    if any(row["alerts"] for row in totals):
        return 2
    return int(any(row["original_failures"] for row in totals))


if __name__ == "__main__":
    raise SystemExit(main())
