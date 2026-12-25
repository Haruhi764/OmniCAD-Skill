"""Read-only display audit of the 13 redraw pairs. Standard library, ASCII DXF.

No CAD engine, project imports, regeneration, font loading or files named by input.
The manifest is the intent. The native definition, cached ink and supporting
model geometry are measured separately from the actual on-disk records.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import argparse
import json
import math
import re
import stat


SHEETS = ("A-01", "A-02", "A-03", "C-01", "C-02", "L-01", "M-01", "M-02",
          "M-03", "P-01", "S-01", "W-01", "I-01")
UNITS = {"mm": (4, 1.), "in": (1, 25.4)}
KINDS = {"line": "LINE", "polyline": "LWPOLYLINE", "circle": "CIRCLE", "arc": "ARC",
         "text": "TEXT", "mtext": "MTEXT", "mleader": "MULTILEADER",
         "pattern_hatch": "HATCH", "spline": "SPLINE", "ellipse": "ELLIPSE",
         "linear_dimension": "DIMENSION"}
EPS = 1e-7  # numeric agreement in file coordinates, not manufacturing tolerance
INVALID = (ValueError, TypeError, KeyError, IndexError, ArithmeticError)


def need(ok, why):
    if not ok:
        raise ValueError(why)


def number(value):
    n = float(value)
    need(math.isfinite(n) and type(value) is not bool, "non-finite or invalid number")
    return n


def near(a, b):
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(near(x, y) for x, y in zip(a, b))
    return abs(number(a) - number(b)) <= EPS


class Tags(list):
    """Keep repeated values and their positions. Never silently pick a duplicate."""
    def all(self, code):
        return [v for c, v in self if c == code]

    def one(self, code, default=None):
        values = self.all(code)
        if not values and default is not None:
            return default
        need(len(values) == 1, f"expected one group {code}, got {len(values)}")
        return values[0]

    def n(self, code, default=None):
        return number(self.one(code, default))

    def xy(self, code=10):
        need(self.n(code+20, 0) == 0, "out of XY plane")
        return self.n(code), self.n(code+10)

    def app(self, name):
        starts = [i for i, tag in enumerate(self) if tag == (1001, name)]
        need(len(starts) == 1, "missing or duplicate " + name)
        i = starts[0]+1
        stop = next((j for j in range(i, len(self)) if self[j][0] == 1001), len(self))
        return Tags(self[i:stop])


def records(raw):
    lines = raw.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    need(len(lines) % 2 == 0, "broken tag pair")
    row = Tags()
    for i in range(0, len(lines), 2):
        code = int(lines[i])
        if code == 0 and row:
            yield row
            row = Tags()
        row.append((code, lines[i+1]))
    need(row == [(0, "EOF")], "missing terminal EOF")


class Drawing:
    def __init__(self, raw):
        self.tables = defaultdict(dict)
        self.appid = None
        self.blocks, self.model, self.views = {}, {}, []
        self.header = {}
        section, block = "", None
        handles = set()
        for r in records(raw):
            kind = r.one(0)
            if kind == "SECTION":
                need(r[1][0] == 2, "missing section name")
                section = r[1][1]
                if section == "HEADER":
                    for i, (c, name) in enumerate(r):
                        if c == 9 and name in ("$INSUNITS", "$MEASUREMENT"):
                            need(name not in self.header, "duplicate header field")
                            self.header[name] = int(r[i+1][1])
                continue
            if kind == "ENDSEC":
                section = ""
                continue
            if section not in ("TABLES", "BLOCKS", "ENTITIES"):
                continue
            if r.all(5):
                h = r.one(5)
                need(h not in handles, "duplicate handle " + h)
                handles.add(h)
            if section == "TABLES" and kind in ("BLOCK_RECORD", "LAYER", "STYLE", "DIMSTYLE"):
                key = r.one(2).casefold()
                need(key not in self.tables[kind], "duplicate table key " + key)
                self.tables[kind][key] = r
            if section == "BLOCKS":
                if kind == "BLOCK":
                    name = r.one(2)
                    need(block is None and name not in self.blocks, "duplicate or nested block")
                    block = self.blocks[name] = [r]
                elif kind == "ENDBLK":
                    need(block is not None, "orphan ENDBLK")
                    block = None
                else:
                    need(block is not None, "orphan block member")
                    block.append(r)
            if section == "ENTITIES":
                if r.one(330) == self.table("BLOCK_RECORD", "*Model_Space").one(5):
                    need(r.n(67, 0) == 0, "model owner mismatch")
                    ids = [v for c,v in r if c == 1001 and v in ("OMNICAD", "SATURNCAD")]
                    need(len(ids) == 1 and self.appid in (None, ids[0]), "mixed or missing drawing ID")
                    self.appid = ids[0]
                    data = r.app(self.appid)
                    key = data.one(1000)
                    need(len(data) == 1 and key and key not in self.model, "ambiguous model ID " + key)
                    self.model[key] = r
                elif kind == "VIEWPORT" and r.n(69) != 1:
                    self.views.append(r)
                elif kind in ("TEXT", "MTEXT", "DIMENSION", "MULTILEADER", "INSERT"):
                    raise ValueError("unexpected paper annotation " + kind)
        need(block is None and len(self.blocks["*Model_Space"]) == 1, "model storage")

    def table(self, kind, name):
        return self.tables[kind][name.casefold()]

    def block(self, name):
        header, *parts = self.blocks[name]
        owner = self.table("BLOCK_RECORD", name).one(5)
        need(near(header.xy(), (0, 0)) and all(r.one(330) == owner for r in (header, *parts)),
             "block origin or ownership " + name)
        return parts

    def visible(self, r):
        layer = self.table("LAYER", r.one(8))
        return (r.n(60, 0) == 0 and layer.n(62) > 0 and not int(layer.one(70)) & 1
                and layer.n(290, 1) == 1 and not r.all(440)
                and layer.one(5) not in self.views[0].all(331))


def overrides(r):
    data = r.app("ACAD")
    need(data[:2] == [(1000, "DSTYLE"), (1002, "{")] and data[-1] == (1002, "}")
         and len(data) % 2 == 1, "invalid DSTYLE enclosure")
    result = {}
    for i in range(2, len(data)-1, 2):
        code, key = data[i]
        group, value = data[i+1]
        k = int(key)
        expected = (1000 if k == 3 else 1005 if k in (340, 342) else
                    1040 if k in (41, 42, 44, 140, 144, 147) else
                    1070 if k in (77, 78, 176, 177, 178, 271, 276, 277, 278) else None)
        need(code == 1070 and group == expected and k not in result,
             f"unknown, mistyped or repeated DSTYLE {k}")
        if group == 1070:
            need(-32768 <= int(value) <= 32767, "invalid DSTYLE integer")
        result[k] = value
    return result


def vertices(r):
    points = []
    for i, (c, x) in enumerate(r):
        if c != 10:
            continue
        need(r[i+1][0] == 20, "vertex pair")
        bulge = number(r[i+2][1]) if i+2 < len(r) and r[i+2][0] == 42 else 0.
        points.append((number(x), number(r[i+1][1]), bulge))
    need(len(points) == r.n(90) and len(r.all(20)) == len(points)
         and len(r.all(42)) == sum(bool(p[2]) for p in points) and r.n(38, 0) == 0,
         "unsupported polyline vertex layout")
    return points


def arc_of(a, b):
    """Centre from signed chord sagitta, including major arcs."""
    x, y, bulge = a
    dx, dy = b[0]-x, b[1]-y
    scale = (1/bulge - bulge)/4
    centre = x + dx/2 - dy*scale, y + dy/2 + dx*scale
    return centre, math.dist(a[:2], centre), 4*math.atan(bulge)


def on_arc(p, centre, radius, start, sweep):
    if abs(math.dist(p, centre)-radius) > EPS:
        return False
    theta = math.atan2(p[1]-centre[1], p[0]-centre[0])
    offset = ((theta-start)*math.copysign(1, sweep)) % math.tau
    return min(max(0, offset-abs(sweep)), math.tau-offset)*radius <= EPS


def contact(p, shape):
    kind, data = shape
    if kind == "CIRCLE":
        return "rim" if near(math.dist(p, data[0]), data[1]) else None
    if kind == "ARC":
        c, radius, start, end = data
        return "arc" if on_arc(p, c, radius, math.radians(start), math.radians((end-start) % 360)) else None
    for a, b in zip(data, data[1:]):
        if near(p, a[:2]) or near(p, b[:2]):
            return "vertex"
        if len(a) == 3 and a[2]:
            c, radius, sweep = arc_of(a, b)
            if on_arc(p, c, radius, math.atan2(a[1]-c[1], a[0]-c[0]), sweep):
                return "bulge"
        else:
            dx, dy = b[0]-a[0], b[1]-a[1]
            t = ((p[0]-a[0])*dx + (p[1]-a[1])*dy)/(dx*dx+dy*dy)
            if 0 < t < 1 and near(p, (a[0]+t*dx, a[1]+t*dy)):
                return "segment"
    return None


def label_value(raw, template, inches):
    """Parse the complete cached run, including prefixes, separators and units."""
    pre, post = template.split("<>")
    need(raw.startswith(pre) and raw.endswith(post) and len(raw) > len(pre)+len(post), "affix")
    body = raw[len(pre):len(raw)-len(post)]
    if inches:
        match = re.fullmatch(r"([0-9]+)'-([0-9]{1,2})\"", body)
        need(match and int(match[2]) < 12, "feet/inches syntax")
        return 12*int(match[1])+int(match[2])
    need(re.fullmatch("[0-9]+", body), "expected whole millimetres")
    return int(body)


def normal(r):
    return (r.n(210, 0), r.n(220, 0), r.n(230, 1)) == (0, 0, 1)


def chain_map(job, specs):
    owners = {}
    for req in job["requirements"]:
        need(req["scope"] == "required" and req.get("visual") is True, "scope changed")
        for key in req["entities"]:
            need(key not in owners, "duplicate requirement reference")
            owners[key] = req["id"]
    need(set(owners) == set(specs) and len(set(owners.values())) == len(job["requirements"]),
         "incomplete requirement coverage")
    return owners


class Audit:
    def __init__(self, job, raw, result):
        self.job, self.result = job, result
        self.sheet = job["drawing_id"]
        self.d = Drawing(raw)
        self.specs = {e["id"]: e for e in job["entities"]}
        need(len(self.specs) == len(job["entities"]), "duplicate manifest ID")
        self.owner = chain_map(job, self.specs)
        self.shapes, self.labels, self.tips = {}, {}, {}
        self.dims = result["dimensions"]
        self.unit, self.mm = UNITS[job["units"]]
        self.scale = number(job["sheet"]["scale_denominator"])
        self.font = self.d.table("STYLE", self.d.appid + "_TEXT")

    def check(self, key, code, ok, **detail):
        if not ok:
            self.result["errors"].append({"id": key, "code": code, **detail})

    def in_view(self, p):
        return all(abs(x-c) <= size/2 + EPS for x, c, size in zip(p, self.view_centre, self.view_size))

    def run(self):
        job, d = self.job, self.d
        need(job["version"] == 2 and self.sheet in SHEETS and self.scale > 0
             and job.get("display_units", job["units"]) == job["units"], "unsupported manifest")
        self.check(self.sheet, "units", d.header == {"$INSUNITS": self.unit,
                   "$MEASUREMENT": int(self.unit == 4)})
        view, = d.views
        page = UNITS[job["sheet"].get("paper_units", "mm")][1]
        ratio = view.n(45)*self.mm/(view.n(41)*page)
        self.view_centre = view.xy(12)
        self.view_size = view.n(45)*view.n(40)/view.n(41), view.n(45)
        self.check(self.sheet, "viewport", near(ratio, self.scale) and view.n(68) > 0
                   and near([view.n(i) for i in (16, 26, 36, 17, 27, 37)], [0, 0, 1, 0, 0, 0])
                   and view.n(40) > 0 and view.n(41) > 0 and not view.all(340)
                   and view.n(51, 0) == 0 and near(view.xy(12), job["sheet"]["view_center"]))
        self.result["scale_denominator"] = ratio
        font = self.font
        self.check(self.sheet, "font_reference", font.one(3).casefold() == job["font"].casefold()
                   and font.n(70) == 0
                   and not font.one(4, "") and font.n(40) == font.n(50) == font.n(71) == 0
                   and font.n(41) == 1)
        self.result["font_reference"] = font.one(3)
        self.result["inventory"] = dict(Counter(r.one(0) for r in d.model.values()))
        self.check(self.sheet, "model_ids", self.specs.keys() == d.model.keys(),
                   missing=sorted(self.specs.keys()-d.model.keys()), extra=sorted(d.model.keys()-self.specs.keys()))
        self.result["requirements"] = [{"id": req["id"], "statement": req["statement"],
            "declared": len(req["entities"]), "found": sum(i in d.model for i in req["entities"]),
            "visual_review_pending": True} for req in job["requirements"]]
        planned = {k for k, e in self.specs.items() if e["type"] == "linear_dimension"}
        if "drafting" in job:
            required = job["drafting"]["required_dimensions"]
            self.check(self.sheet, "required_dimensions", len(required) == len(planned) and set(required) == planned)
        names = [r.one(2) for r in d.model.values() if r.one(0) == "DIMENSION"]
        self.check(self.sheet, "dimension_blocks", len(names) == len(set(names)) == len(planned)
                   and set(names) == {n for n in d.blocks if re.fullmatch(r"\*D[0-9]+", n)})
        for key, s in self.specs.items():
            if key not in d.model:
                continue
            r = d.model[key]
            try:
                self.check(key, "kind_layer", r.one(0) == KINDS[s["type"]] and r.one(8) == s["layer"])
                self.check(key, "visibility", d.visible(r))
                if s["type"] in ("line", "circle", "polyline", "arc"):
                    self.geometry(key, s, r)
                elif s["type"] in ("text", "mtext", "mleader"):
                    self.lettering(key, s, r)
            except INVALID as exc:
                self.check(key, "entity_structure", False, reason=str(exc))
        for key in sorted(planned):
            try:
                self.dimension(key, self.specs[key], d.model[key])
            except INVALID as exc:
                self.check(key, "dimension_structure", False, reason=str(exc))
        self.chains()
        self.engineering()

    def geometry(self, key, s, r):
        kind = r.one(0)
        if kind == "LINE":
            observed, expected = [r.xy(), r.xy(11)], [s["start"], s["end"]]
        elif kind == "LWPOLYLINE":
            observed = vertices(r)
            expected = [(*v[:2], v[2] if len(v) == 3 else 0.) for v in s["points"]]
            self.check(key, "closure", bool(int(r.one(70)) & 1) == s["closed"])
            if int(r.one(70)) & 1:
                observed.append(observed[0])
                expected.append(expected[0])
        else:
            observed, expected = [r.xy(), r.n(40)], [s["center"], s["radius"]]
            if kind == "ARC":
                observed.extend([r.n(50), r.n(51)])
                expected.extend([s["start_angle"], s["end_angle"]])
        self.check(key, "feature_geometry", near(observed, expected) and normal(r))
        self.shapes[key] = kind, observed

    def lettering(self, key, s, r):
        kind = r.one(0)
        if kind == "MULTILEADER":
            begin, end = r.index((300, "CONTEXT_DATA{")), r.index((301, "}"))
            first = r.index((302, "LEADER{"))
            ctx, outer = Tags(r[begin+1:first]), Tags(r[end+1:])
            text, anchor, height = ctx.one(304), ctx.xy(12), ctx.n(41)
            self.check(key, "leader_style", ctx.one(340) == outer.one(343) == self.font.one(5)
                       and ctx.n(290) == 1 and outer.n(172) == 2 and ctx.n(42) == 0
                       and near(ctx.xy(13), (1, 0)) and near(ctx.n(140), s["arrow_size"])
                       and outer.n(170) == {"straight": 1, "spline": 2}[s["leader_type"]])
            starts = [i for i in range(first, end) if r[i] == (304, "LEADER_LINE{")]
            need(len(starts) == len(s["leaders"]) == r.count((305, "}"))
                 and r.count((302, "LEADER{")) == r.count((303, "}")) == 1, "leader branches")
            self.tips[key] = []
            for i, (at, branch) in enumerate(zip(starts, s["leaders"])):
                part = Tags(r[at+1:r.index((305, "}"), at)])
                pts = [(number(v), number(part[t+1][1])) for t, (c, v) in enumerate(part)
                       if c == 10 and part[t+1][0] == 20]
                self.check(key, "leader_witness", part.n(91) == i and near(pts, branch["points"])
                           and branch["side"] == ("right" if pts[0][0] > anchor[0] else "left")
                           and len(pts) == len(part.all(10)) == len(part.all(20))
                           and all(number(z) == 0 for z in part.all(30)))
                self.tips[key].append(pts[0])
        else:
            text, height = "".join(r.all(3))+r.one(1), r.n(40)
            self.check(key, "text_style", r.one(7) == self.d.appid + "_TEXT" and normal(r)
                       and near(r.n(50, 0), s.get("rotation", 0)))
            if kind == "TEXT":
                mode = r.n(72, 0), r.n(73, 0)
                want = {"LEFT": (0, 0), "RIGHT": (2, 0), "MIDDLE_CENTER": (1, 2)}[s.get("align", "LEFT")]
                anchor = r.xy(10 if mode == (0, 0) else 11)
                self.check(key, "text_alignment", mode == want and r.n(71, 0) == r.n(51, 0) == 0
                           and r.n(41, 1) == 1)
            else:
                anchor = r.xy()
                self.check(key, "mtext_layout", r.n(71) == 1 and near(r.n(41), s["width"])
                           and r.n(72, 1) in (1, 5) and not r.all(11))
        self.labels[key] = text
        self.check(key, "characters", text == s["text"], expected=s["text"], actual=text)
        self.check(key, "unsupported_text", "\ufffd" not in text and all(c.isprintable() for c in text)
                   and not any(marker in text for marker in ("%<", "\\U+", "\\S", "%%")))
        self.check(key, "text_outside_view", self.in_view(anchor))
        self.check(key, "text_position", near(anchor, s["insert"]) and near(height, s["height"]))
        self.result["labels"][key] = dict(kind=kind, text=text, anchor=anchor, height=height,
                                          requirement=self.owner[key])
        if kind == "MULTILEADER":
            self.result["labels"][key].update(leader_type=outer.n(170), tips=self.tips[key])

    def witnesses(self, key, points):
        found = []
        for p in points:
            candidates = []
            for other, shape in self.shapes.items():
                if self.owner[other] != self.owner[key] or self.d.model[other].one(8) not in (
                        "CUT", "EDGE", "FINE", "PROFILE"):
                    continue
                if hit := contact(p, shape):
                    candidates.append([other, hit])
            self.check(key, "unsupported_witness", bool(candidates), point=p)
            found.append({"point": p, "contacts": candidates})
        return found

    def dimension(self, key, s, r):
        need(r.one(0) == "DIMENSION" and s["angle"] in (0, 90), "only orthogonal native dimensions")
        axis = int(s["angle"] == 90)
        a, b, base, centre = r.xy(13), r.xy(14), r.xy(), r.xy(11)
        angle = math.radians(r.n(50))
        value = abs((b[0]-a[0])*math.cos(angle) + (b[1]-a[1])*math.sin(angle))
        self.check(key, "native_subclass", r.all(100) == ["AcDbEntity", "AcDbDimension",
                   "AcDbAlignedDimension", "AcDbRotatedDimension"] and not r.all(12))
        self.check(key, "dimension_axis", r.n(70) == 32 and near(r.n(50), s["angle"])
                   and normal(r) and r.n(51, 0) == r.n(52, 0) == r.n(53, 0) == 0)
        self.check(key, "witness_identity", near(a, s["start"]) and near(b, s["end"]))
        self.check(key, "dimension_base", near(base, s["base"]) and near(base[axis], a[axis]))
        self.check(key, "nominal", value > EPS and near(value, s["expected"])
                   and near(value, abs(s["start"][axis]-s["end"][axis])),
                   measured=value, nominal=s["expected"])
        self.check(key, "stored_measurement", not r.all(42) or near(r.n(42), value))
        self.check(key, "native_text_override", r.one(1) == "<>")
        style = self.d.table("DIMSTYLE", r.one(3))
        overrides_ = overrides(r)

        def setting(code, default=None):
            return overrides_[code] if code in overrides_ else style.one(code, default)

        def n(code):
            return number(setting(code))

        template = s.get("display", "<>")
        inches = s.get("dimlunit") == "architectural"
        need(template.count("<>") == 1 and inches == (self.unit == 1), "unsupported display")
        self.check(key, "dimpost", setting(3, "<>") == template)
        self.check(key, "dimtad", n(77) == 0, effective=n(77))
        # With DIMTAD zero, an inherited vertical factor still matters. Keep
        # the observed fit and positioning settings separate from DIMTAD.
        self.check(key, "native_placement", n(145) == n(280) == n(288) == 0 and n(289) == 3,
                   dimtvp=n(145), dimjust=n(280), dimtmove=n(288), dimatfit=n(289))
        self.check(key, "dimension_format", n(144) == n(40) == 1 and n(277) == (4 if inches else 2)
                   and n(78) == (0 if inches else 8) and n(278) == 46 and n(276) == 0
                   and n(271) == s.get("dimdec", n(271)) and n(271) in (2, 3)
                   and all(n(k) == 0 for k in (45, 71, 72, 73, 74, 75, 76, 170, 173, 174, 175,
                                                 176, 177, 178, 279, 281, 282)))
        name = r.one(2)
        parts = self.d.block(name)
        groups = defaultdict(list)
        for item in parts:
            groups[item.one(0)].append(item)
        need(set(groups) == {"LINE", "INSERT", "POINT", "MTEXT"} and len(groups["MTEXT"]) == 1,
             "unexpected anonymous block contents")
        t = groups["MTEXT"][0]
        raw = "".join(t.all(3))+t.one(1)
        # These blocks have lines on layer 0, labels and arrows on the
        # dimension layer, plus construction points on non-plotting Defpoints.
        self.check(key, "cache_visibility", all(self.d.visible(p) and normal(p)
                   and p.one(8) == ("0" if p.one(0) == "LINE" else s["layer"])
                   for p in parts if p.one(0) != "POINT"))
        self.check(key, "cache_anchor", near(t.xy(), centre) and near(t.n(50, 0), s["angle"])
                   and not t.all(11) and t.n(71) == r.n(71) == 5 and t.n(41, 0) == 0
                   and t.n(72, 1) in (1, 5))
        self.check(key, "dimension_outside_view", all(self.in_view(p) for p in (a, b, base, centre, t.xy())))
        h = n(140)
        declared = self.job.get("drafting", {}).get("style", {}).get("dimtxt")
        self.check(key, "cache_style", h > 0 and near(t.n(40), h)
                   and t.one(7) == self.d.appid + "_TEXT" and setting(340) == self.font.one(5)
                   and (declared is None or near(h*self.mm/self.scale, declared)))
        whole = round(number(s["expected"]))
        display = f"{whole//12}'-{whole%12}\"" if inches else str(whole)
        wanted = template.replace("<>", display)
        self.check(key, "cache_characters", near(s["expected"], whole) and raw == wanted,
                   expected=wanted, actual=raw)
        try:
            printed = label_value(raw, template, inches)
        except ValueError:
            printed = None
        self.check(key, "cache_value", printed is not None and near(value, printed),
                   measured=value, printed=printed)
        info = self.dims[key] = dict(handle=r.one(5), block=name, requirement=self.owner[key],
            witnesses=self.witnesses(key, (a, b)), axis=int(r.n(50)), measured=value,
            nominal=s["expected"], mm=value*self.mm, cache=raw, display_value=printed,
            dimpost=setting(3, "<>"), dimtad_table=style.n(77), dimtad_effective=n(77),
            dimtvp=n(145), dimjust=n(280), dimtmove=n(288), dimatfit=n(289),
            dimtad_override=77 in overrides_, dimlfac=n(144), dimlunit=n(277), scaled_value=value*n(144),
            native_text=r.one(1), stored_42=r.n(42) if r.all(42) else None,
            dimdec=n(271), dimzin=n(78), text_anchor=centre, cached_anchor=t.xy())
        if inches and whole % 12 == 0:
            self.result["review"].append(dict(id=key, reason="native_zero_inches_format",
                                              cached_text=raw, dimzin=n(78)))
        self.ink(key, axis, a, b, base, centre, groups, n, setting(342, ""), info)

    def ink(self, key, axis, a, b, base, centre, groups, n, arrow_handle, info):
        # Decompose actual line segments along and perpendicular to the measured axis.
        # Do not assume block entity order or use the label to infer endpoints.
        cross = 1-axis
        v = base[cross]
        lo, hi = sorted((a[axis], b[axis]))
        mid = (lo+hi)/2
        delta = centre[cross]-v
        ticks = self.job["sheet"].get("architectural_ticks", False)
        arrow = "_ARCHTICK" if ticks else "_CLOSEDFILLED"
        self.check(key, "arrow_style", arrow_handle == (self.d.table("BLOCK_RECORD", arrow).one(5)
                                                         if ticks else ""))
        self.check(key, "definition_points", len(groups["POINT"]) == 3
                   and all(p.one(8).casefold() == "defpoints" for p in groups["POINT"])
                   and near(sorted(p.xy() for p in groups["POINT"]), sorted((base, a, b))))
        spans, extensions = [], []
        for line in groups["LINE"]:
            p, q = line.xy(), line.xy(11)
            if near(p[cross], v) and near(q[cross], v):
                spans.append(sorted((p[axis], q[axis])))
            elif near(p[axis], q[axis]):
                extensions.append((p[axis], sorted((p[cross], q[cross]))))
            else:
                self.check(key, "unexpected_stroke", False)
        expected = []
        need(n(41) > 0 and n(42) >= 0 and n(44) >= 0 and n(147) >= 0, "negative style length")
        for w in (a, b):
            sign = math.copysign(1, v-w[cross])
            expected.append((w[axis], sorted((w[cross]+sign*n(42), v+sign*n(44)))))
        self.check(key, "extension_strokes", near(sorted(extensions), sorted(expected)))
        inserts = sorted(groups["INSERT"], key=lambda r: r.xy()[axis])
        self.check(key, "arrow_count", len(inserts) == 2)
        for ins, u, rotation in zip(inserts, (lo, hi), (180, 0)):
            tip = ins.xy()
            self.check(key, "arrow_placement", ins.one(2) == arrow and near(tip[axis], u)
                       and near(tip[cross], v) and near(ins.n(41), n(41)) and near(ins.n(42), n(41))
                       and near(ins.n(50, 0) % (180 if ticks else 360),
                                (rotation+axis*90) % (180 if ticks else 360)))
        symbol, = self.d.block(arrow)
        if ticks:
            correct = symbol.one(0) == "LWPOLYLINE" and near(vertices(symbol), [(-.5, -.5, 0), (.5, .5, 0)])
        else:
            correct = (symbol.one(0) == "SOLID" and near(symbol.xy(11), (0, 0))
                       and near(symbol.xy(12), symbol.xy(13)) and near(symbol.n(10), -1)
                       and near(symbol.n(12), -1) and near(symbol.n(20), -symbol.n(22)) and symbol.n(20) > 0)
        self.check(key, "arrow_symbol", correct and self.d.visible(symbol))
        spans.sort()
        inset = 0 if ticks else n(41)
        self.check(key, "measurement_line", len(spans) in (1, 2) and near(spans[0][0], lo+inset)
                   and near(spans[-1][1], hi-inset) and all(x < y for x, y in spans))
        self.check(key, "label_midpoint", near(centre[axis], mid))
        info.update(line_segments=spans, offset_paper_mm=delta*self.mm/self.scale,
                    height_paper_mm=n(140)*self.mm/self.scale, arrow=arrow)
        # A descriptive fit proxy for this corpus, not a font metric or CAD rule.
        available = hi-lo-2*inset
        envelope = len(info["cache"])*n(140)+2*n(147)
        info["fit_margin_proxy_mm"] = (available-envelope)*self.mm/self.scale
        if (len(spans) == 2) != (available >= envelope):
            self.result["review"].append({"id": key, "reason": "fit_proxy_disagrees"})
        if len(spans) == 2:
            gap = spans[1][0]-spans[0][1]
            self.check(key, "inline_gap", near(delta, 0) and gap >= n(140)
                       and near(mid-spans[0][1], spans[1][0]-mid))
            info["gap_paper_mm"] = gap*self.mm/self.scale
        elif len(spans) == 1:
            # Fit can move a short label despite effective DIMTAD=0. Check
            # clearance and report the actual offset, never certify glyph ink.
            self.check(key, "unsplit_clearance", abs(delta)+EPS >= n(140)/2+n(147))
            self.result["review"].append({"id": key, "reason": "offset_label",
                                          "offset_paper_mm": info["offset_paper_mm"]})

    def chains(self):
        for chain in self.job.get("drafting", {}).get("chains", []):
            key = chain["id"]
            try:
                parts = [self.dims[i] for i in chain["dimensions"]]
                total = self.dims[chain["total"]] if "total" in chain else None
                a = parts[0]["witnesses"][0]["point"]
                b = parts[-1]["witnesses"][1]["point"]
                axis = parts[0]["axis"] // 90
                self.check(key, "chain_order", len(parts) >= 2
                           and all(t["axis"] == parts[0]["axis"] for t in parts)
                           and all(near(i["witnesses"][1]["point"], j["witnesses"][0]["point"])
                                   for i, j in zip(parts, parts[1:])))
                span = abs(b[axis]-a[axis])
                sums = [math.fsum(p[k] for p in parts) for k in ("measured", "display_value", "nominal")]
                self.check(key, "chain_sum", all(near(n, span) for n in sums))
                if total:
                    self.check(key, "chain_total", near([w["point"] for w in total["witnesses"]], [a, b])
                               and near(total["measured"], span) and near(total["display_value"], span))
                self.result["chains"][key] = {"span": span, "measured": sums[0], "display": sums[1],
                                               "nominal": sums[2], "total_id": chain.get("total")}
            except INVALID as exc:
                self.check(key, "chain_incomplete", False, reason=str(exc))

    def engineering(self):
        """Specific cross-checks of printed claims against physically separate records."""
        sheet, labels, checks = self.sheet, self.labels, self.result["engineering"]

        def measure(key):
            return self.dims[key]["measured"]

        def points(key):
            return self.shapes[key][1]

        def spread(key, axis):
            values = [p[axis] for p in points(key)]
            return max(values)-min(values)

        def claim(name, observed, ok):
            checks[name] = {"observed": observed, "matches": bool(ok)}
            self.check(name, "engineering_claim", ok)

        def diameter(prefix, label, count=True):
            circles = [data for key, (kind, data) in self.shapes.items()
                       if key.startswith(prefix) and kind == "CIRCLE"]
            first = 2*circles[0][1]
            printed = re.fullmatch(r"([0-9]+) × Φ([0-9]+)" if count else r"[^Φ]*Φ([0-9]+)", labels[label])
            claim(label, [len(circles), first], printed and near(first, printed.groups()[-1])
                  and all(near(2*r, first) for _, r in circles)
                  and (not count or int(printed[1]) == len(circles)))
            return [c for c, _ in circles]

        if sheet != "I-01":
            claim("title", labels["title.text5"], labels["title.text1"] == sheet
                  and labels["title.text2"] == self.job["title"] and labels["title.text4"] == "毫米"
                  and labels["title.text5"] == f"1 : {self.scale:g}")
        if sheet == "A-01":
            for direction in ("width", "depth"):
                floors = [measure(f"floor{i}.{direction}.total") for i in (1, 2)]
                claim(direction, floors, near(*floors))
        elif sheet == "A-02":
            heights = [measure(k+".height") for k in ("south", "east")]
            floors = [checks_["span"] for k, checks_ in self.result["chains"].items()
                      if k.endswith(".storeys")]
            claim("elevations", dict(overall=heights, storeys=floors), near(*heights) and near(*floors))
        elif sheet == "A-03":
            flights = []
            for key in ("section.lower", "section.upper"):
                p = points(key)
                # Follow the ascending surface only. The return contour
                # includes an upward closing edge through the slab thickness.
                drop = next(i for i, (a, b) in enumerate(zip(p, p[1:])) if b[1] < a[1])
                need(near(p[drop][1]-p[drop+1][1], measure("section.slab")), "slab return")
                risers = [(a, b) for a, b in zip(p[:drop], p[1:]) if near(a[0], b[0]) and b[1] > a[1]]
                rise = risers[0][1][1]-risers[0][0][1]
                runs = [abs(b[0][0]-a[1][0]) for a, b in zip(risers, risers[1:])]
                need(all(near(b[1]-a[1], rise) for a, b in risers) and all(near(x, runs[0]) for x in runs),
                     "unequal risers or treads")
                flights.append((len(risers), rise, len(runs), runs[0]))
            n, rise, count, tread = flights[0]
            claim("stair_equations", flights, near(*flights) and
                  self.dims["section.floor"]["cache"] == f"2 × {n} × {rise:g} = {2*n*rise:g}"
                  and self.dims["section.going"]["cache"] == f"{count} × {tread:g} = {count*tread:g}")
        elif sheet == "C-01":
            centres = []
            for label in ("girder", "pad"):
                centres.append([(min(x[0] for x in points(f"end.{label}{i}")) +
                                 max(x[0] for x in points(f"end.{label}{i}")))/2 for i in range(4)])
            claim("four_seats", centres, near(*centres) and
                  all(near(centres[0][i]-centres[0][i-1], measure(f"end.seats.{i}")) for i in range(1, 4)))
        elif sheet == "C-02":
            widths = [spread(f"side.span{i}", 0) for i in range(8)]
            claim("eight_spans", widths, near(sum(widths), measure("plan.length"))
                  and all(near(w, measure(f"side.bays.{i}")) and labels[f"plan.text{i}"] == f"{i:02d}"
                          for i, w in enumerate(widths, 1))
                  and all(labels[f"side.text{i+1}"] == f"P{i}" for i in range(9)))
        elif sheet == "L-01":
            radii = []
            for key in ("walk.edge10000", "walk.edge14000"):
                p = points(key)
                arcs = [arc_of(a, b) for a, b in zip(p, p[1:]) if a[2]]
                need(len(arcs) == 2 and near(arcs[0][1], arcs[1][1]), "path ends")
                radii.append(arcs[0][1])
            claim("walk_radii", radii, [labels[f"walk.text{i}"] for i in (1, 2)] ==
                  [f"R{v:g}" for v in radii] and labels["walk.path_width"] == f"步道宽 {radii[1]-radii[0]:g}"
                  and near(measure("walk.overall"), measure("walk.straight")+2*radii[1]))
        elif sheet == "M-01":
            bore = [diameter("face.bore"+str(i), key, False)[0]
                    for i, key in enumerate(("face.big", "face.small"))]
            envelope = points("face.envelope")
            arcs = [arc_of(a, b) for a, b in zip(envelope, envelope[1:]) if a[2]]
            for i in range(2):
                hub = diameter("face.hub"+str(i), f"face.text{2+2*i}", False)[0]
                claim(f"hub{i}", arcs[i][:2], near(hub, bore[i]) and near(hub, arcs[i][0])
                      and labels[f"face.text{6+i}"] == f"R{arcs[i][1]:g}")
            # Measure each straight side against both inferred arc centres.
            # The right witness lies on the upper common tangent, not the arc apex.
            residuals = []
            for a, b in zip(envelope, envelope[1:]):
                if not a[2]:
                    dx, dy = b[0]-a[0], b[1]-a[1]
                    for (x, y), radius, _ in arcs:
                        distance = abs(dx*(y-a[1])-dy*(x-a[0]))/math.hypot(dx, dy)
                        residuals.append(abs(distance-radius))
            claim("external_tangent_residuals", residuals, len(residuals) == 4 and max(residuals) <= EPS)
            claim("hub_pitch", math.dist(*bore), near(math.dist(*bore), measure("face.pitch"))
                  and near([c[0] for c in bore], [w["point"][0] for w in self.dims["face.pitch"]["witnesses"]]))
            p = points("face.slot")
            first, last = [arc_of(a, b) for a, b in zip(p, p[1:]) if a[2]]
            length = math.dist(first[0], last[0])+first[1]+last[1]
            claim("slot", [length, 2*first[1]], near(first[1], last[1])
                  and near(length, measure("cut.slot_length"))
                  and labels["face.slot_note"] == f"长圆通孔 {length:g} × {2*first[1]:g}")
        elif sheet == "M-02":
            tubes = diameter("plate.tube.", "schedule.value0")
            bolts = diameter("plate.bolt", "schedule.value2")
            centre, radius = points("plate.rim480")
            pitch = min(math.dist(a, b) for i, a in enumerate(tubes) for b in tubes[i+1:])
            claim("tube_pitch", pitch, near(pitch, labels["schedule.value1"]))
            mirror = max(min(math.dist((x, 2*centre[1]-y), p) for p in tubes) for x, y in tubes)
            claim("mirror_error", mirror, mirror <= EPS)
            pcd = [2*math.dist(centre, c) for c in bolts]
            claim("bolt_circle", [min(pcd), max(pcd)], all(near(d, labels["schedule.value3"][1:])
                  for d in pcd) and labels["schedule.value3"].startswith("Φ"))
            diameters = [2*points(n)[1] for n in ("plate.rim414", "plate.rim397")]
            depths = []
            for land in ("cut.land1", "cut.land11"):
                xs = sorted({x[0] for x in points(land)})
                depths.append(xs[1]-xs[0])
            claim("groove", dict(diameters=diameters, depths=depths),
                  near(radius*2, measure("plate.outside")) and self.dims["plate.outside"]["dimpost"] == "%%c<>"
                  and all(labels[f"schedule.value{i}"] == f"Φ{d:g}" for i, d in enumerate(diameters, 4))
                  and all(near(x, labels["schedule.value6"]) for x in depths))
        elif sheet == "M-03":
            bores = diameter("plan.bore", "plan.through")
            recess = diameter("plan.recess", "plan.text19", False)
            widths = [spread(f"front.jaw{i}", 0) for i in range(16)]
            claim("concentric", len(bores), near(sorted(bores), sorted(recess)) and len(bores) == 32)
            claim("jaw_widths", widths, near(sum(widths), measure("front.length"))
                  and all(near(w, measure(f"plan.width.{i}")) and labels[f"plan.text{i}"] == f"{i:02d}"
                          for i, w in enumerate(widths, 1)))
        elif sheet == "P-01":
            claim("hall_length", measure("hall.length"), near(measure("hall.length"), measure("hall.grid.total")))
        elif sheet == "S-01":
            rods = diameter("plan.rod", "plan.rods")
            t = spread("front.web", 0)
            claim("stiffener", t, len(rods) == 4 and labels["plan.stiffener"] == f"板厚 {t:g}"
                  and near(spread("front.plate", 1), measure("front.thickness")))
        elif sheet == "W-01":
            openings = [[spread(f"section.opening{i}", d) for d in (0, 1)] for i in range(2)]
            claim("two_openings", openings, all(near(size, [measure(f"section.bays.{2+2*i}"),
                  measure("section.height.2")]) for i, size in enumerate(openings)))
        elif sheet == "I-01":
            claim("title", labels["view"], labels["no"] == sheet
                  and labels["title"] == self.job["title"].upper()+"   /   PORT SCHEDULE"
                  and labels["view"] == f"FRONT ELEVATION     1 : {self.scale:g}     ANSI B"
                  and near(self.job["sheet"]["size_mm"], [17*25.4, 11*25.4]))
            ports = {k: data for k, (kind, data) in self.shapes.items() if kind == "CIRCLE"}
            xy = {tuple(c) for c, r in ports.values()}
            xs, ys = [sorted({p[d] for p in xy}) for d in (0, 1)]
            pitch = xs[1]-xs[0]
            msg = f"{len(ys)} BANKS  /  {len(xs)} PORTS EACH\\P{len(xy)} PORTS   |   {pitch:g} IN. PITCH"
            claim("port_grid", [len(ys), len(xs), len(xy), pitch],
                  (len(ys), len(xs), len(xy), len(ports)) == (12, 20, 240, 240)
                  and all(near(b-a, pitch) for seq in (xs, ys) for a, b in zip(seq, seq[1:]))
                  and labels["summary"] == msg and labels["unit"] == "UNITS   IN."
                  and all(labels[f"index{i:02d}"] == f"{i+1:02d}" for i in range(20)))
            residuals = []
            for i, y in enumerate(ys):
                for side, j in (("IN", 0), ("OUT", 19)):
                    key = f"bank{side}{i:02d}"
                    c, radius = ports[f"port{i:02d}-{j:02d}"]
                    errors = [math.dist(tip, c)-radius for tip in self.tips[key]]
                    self.result["labels"][key]["tip_rim_delta_in"] = errors
                    residuals.extend(errors)
                    self.check(key, "bank_reference", labels[key] == f"{side} {i+1:02d}"
                               and near(c, (xs[j], y)) and all(abs(v) <= math.sqrt(2)*.005 for v in errors))
            claim("bank_leaders", [len(self.tips), len(residuals)], len(self.tips) == 24 and len(residuals) == 32)
            self.result["review"].append(dict(reason="tip_rim_residual",
                count=sum(abs(v)>EPS for v in residuals), max_mm=max(map(abs, residuals))*self.mm))


def verify(job, raw):
    """Compare one decoded intent and one immutable DXF byte string."""
    sheet = job["drawing_id"]
    result = dict(sheet=sheet, dxf_sha256=sha256(raw).hexdigest(), labels={}, dimensions={},
                  chains={}, engineering={}, review=[], errors=[], requires_review=True, release_ready=False)
    try:
        Audit(job, raw, result).run()
    except (*INVALID, StopIteration) as exc:
        result["errors"].append({"id": sheet, "code": "incomplete_check",
                                 "reason": type(exc).__name__+" "+str(exc)})
    return result


def totals(sheets):
    dimensions = [v for s in sheets for v in s["dimensions"].values()]
    labels = [v for s in sheets for v in s["labels"].values()]
    strings = [v["text"] for v in labels] + [d["cache"] for d in dimensions]
    witnesses = [w for d in dimensions for w in d["witnesses"]]
    chains = [c for s in sheets for c in s["chains"].values()]
    return dict(sheets=len(sheets), model_entities=sum(sum(s.get("inventory", {}).values()) for s in sheets),
                requirements=sum(len(s.get("requirements", [])) for s in sheets),
                label_types=dict(Counter(v["kind"] for v in labels)), dimensions=len(dimensions),
                raw_runs=len(strings), raw_codepoints=sum(map(len, strings)),
                engineering_tokens={t: sum(v.count(t) for v in strings)
                                    for t in ("Φ", "×", "%%c", "\\P", "'", '"')},
                witnesses=len(witnesses), contact_counts=dict(Counter(str(len(w["contacts"])) for w in witnesses)),
                inline=sum(len(d.get("line_segments", [])) == 2 for d in dimensions),
                offset=sum(len(d.get("line_segments", [])) == 1 for d in dimensions),
                chains=len(chains), chains_with_total=sum(c["total_id"] is not None for c in chains),
                errors=sum(len(s["errors"]) for s in sheets))


def character_inventory(sheets):
    """Literal storage, including controls. No claims about font coverage."""
    by_font = defaultdict(Counter)
    for sheet in sheets:
        if "font_reference" not in sheet:
            continue
        counts = by_font[sheet["font_reference"]]
        for source, key in (("labels", "text"), ("dimensions", "cache")):
            for item in sheet[source].values():
                counts.update(item[key])
    return {name: {f"U+{ord(ch):04X}": {"char": ch, "count": counts[ch]}
                   for ch in sorted(counts)} for name, counts in by_font.items()}


def read_input(folder, name):
    path = Path(".local", "evidence", folder, name)
    for item in (*reversed(path.parents), path):
        meta = item.lstat()
        need(not stat.S_ISLNK(meta.st_mode) and
             not getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT, "linked input")
    need(stat.S_ISREG(meta.st_mode) and meta.st_size < 8*1024*1024, "unexpected input")
    return path.read_bytes()


def unique(pairs):
    result = dict(pairs)
    need(len(result) == len(pairs), "duplicate JSON key")
    return result


def audit_batch():
    results = []
    for key in SHEETS:
        folder = "redraw-inch" if key == "I-01" else "redraw-sheets"
        try:
            src = read_input(folder, key+".json")
            job = json.loads(src.decode("utf-8-sig"), object_pairs_hook=unique)
            need(job["drawing_id"] == key, "unexpected drawing ID")
            blob = read_input(folder, key+".dxf")
            report = verify(job, blob)
            report["manifest_sha256"] = sha256(src).hexdigest()
            need(src == read_input(folder, key+".json") and blob == read_input(folder, key+".dxf"),
                 "inputs changed during check")
        except (*INVALID, OSError) as exc:
            report = dict(sheet=key, labels={}, dimensions={}, chains={}, requires_review=True,
                          release_ready=False, errors=[dict(id=key, code="input", reason=str(exc))])
        results.append(report)
    return {"totals": totals(results), "sheets": results, "raw_characters_by_font": character_inventory(results),
            "requires_review": True, "release_ready": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the detailed report to stdout")
    args = parser.parse_args()
    report = audit_batch()
    if not args.json:
        for row in report["sheets"]:
            print(row["sheet"], "dimensions", len(row["dimensions"]), "labels", len(row["labels"]),
                  "errors", len(row["errors"]), "review", len(row.get("review", [])))
        print("Visual review still required. No native CAD redraw or release check.")
    print(json.dumps(report if args.json else report["totals"], indent=2, ensure_ascii=False, allow_nan=False))
    raise SystemExit(2 if report["totals"]["errors"] else 0)
