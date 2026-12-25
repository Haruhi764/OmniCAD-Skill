"""Small drafting vocabulary for the original examples. All part coordinates are mm."""
from collections import Counter
from math import cos, radians, sin

from saturncad import manifest


# A3, 10 mm frame and 7 mm clearance in the single reference viewport.
WIDTH, HEIGHT = 386, 263
FONT = "Deng.ttf"
# Layer, ACI, width in hundredths of a millimetre.
PENS = {
    "CUT": (7, 50), "EDGE": (7, 35), "FINE": (7, 18), "GLASS": (142, 25),
    "MUTE": (253, 13), "AXIS": (8, 13), "SHADE": (253, 13),
    "INK": (7, 25), "KEY": (144, 35), "MARK": (32, 35), "DIM": (145, 18),
    "NOTE": (7, 18), "GUIDE": (8, 18),
}


def box(x, y, w, h):
    if w <= 0 or h <= 0:
        raise ValueError("Positive rectangle size required")
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def polar(x, y, r, angle):
    t = radians(angle)
    return x + r * cos(t), y + r * sin(t)


class Sheet:
    def __init__(self, code, title, subject, scale, profile, *, ticks=False):
        self.scale = scale
        self.code = code
        self.title = title
        self.items = []
        self.requirements = []
        self.chains = []
        self.profile = profile
        self.ticks = ticks
        top = self.view("title", "图名、视图索引与比例", 0, 0)
        # Only the title strip uses physical paper coordinates.
        top.factor = scale
        top.fill(box(2, 246, 1.8, 11), "MARK")
        top.text(9, 251.5, code, 4.6, "KEY", "LEFT")
        top.line((33, 246), (33, 257), "MUTE")
        top.text(40, 251.5, title, 5.5, "INK", "LEFT")
        top.text(290, 251.5, subject, 3.1, "KEY", "RIGHT")
        top.line((301, 246), (301, 257), "MUTE")
        top.text(321, 251.5, "毫米", 2.9, "GUIDE")
        top.text(362, 251.5, f"1 : {scale:g}", 3.6, "INK")
        top.line((2, 240), (384, 240), "KEY")

    def view(self, prefix, subject, x, y):
        """Locate a local mm origin at (x, y) paper mm from the viewport corner."""
        return View(self, prefix, subject, x, y)

    def job(self):
        layers = {e["layer"] for e in self.items}
        dimensions = [e["id"] for e in self.items if e["type"].endswith("_dimension")]
        return manifest.validate({
            "version": 2, "units": "mm", "font": FONT, "drawing_id": self.code,
            "title": self.title, "required_formats": ["dxf"],
            "layers": {k: {"color": c, "weight": w,
                           "linetype": "CENTER" if k == "AXIS" and self.scale <= 5 else "CONTINUOUS"}
                       for k, (c, w) in PENS.items() if k in layers},
            "entities": self.items, "requirements": self.requirements,
            "sheet": {"size_mm": [420, 297], "left_margin": 10, "edge_margin": 10,
                      "scale_denominator": self.scale, "view_center": [WIDTH*self.scale/2, HEIGHT*self.scale/2],
                      "include_frame": True, "include_title_block": False, "architectural_ticks": self.ticks},
            "drafting": {"profile": self.profile, "paper": "A3", "style": {"dimtxt": 2.65},
                         "dimension_layer": "DIM", "required_dimensions": dimensions,
                         "critical_layers": sorted(layers & {"CUT", "EDGE", "FINE", "GLASS", "MARK", "KEY"}),
                         "chains": self.chains},
        })


class View:
    factor = 1

    def __init__(self, sheet, prefix, subject, x, y):
        self.sheet, self.prefix, self.s = sheet, prefix, sheet.scale
        self.origin = (x*self.s, y*self.s)
        self.count = Counter()
        self.ids = []
        self.source = f"原创参数 {sheet.code} / {subject} / {prefix}"
        sheet.requirements.append({
            "id": prefix, "statement": f"核对{subject}的图形和标注",
            "source": self.source, "scope": "required", "visual": True, "entities": self.ids,
        })

    def pt(self, p):
        x, y, *b = p
        return [self.origin[0] + self.factor*x, self.origin[1] + self.factor*y, *b]

    def put(self, kind, layer, tag, **params):
        self.count[kind] += 1
        key = f"{self.prefix}.{tag or kind + str(self.count[kind])}"
        self.sheet.items.append(dict(id=key, layer=layer, type=kind, source=self.source, **params))
        self.ids.append(key)
        return key

    def line(self, a, b, layer="FINE", tag=None):
        return self.put("line", layer, tag, start=self.pt(a), end=self.pt(b))

    def path(self, pts, layer="EDGE", tag=None, closed=False):
        return self.put("polyline", layer, tag, points=[self.pt(p) for p in pts], closed=closed)

    def loop(self, pts, layer="EDGE", tag=None):
        return self.path(pts, layer, tag, True)

    def rect(self, x, y, w, h, layer="EDGE", tag=None):
        return self.loop(box(x, y, w, h), layer, tag)

    def circle(self, x, y, r, layer="EDGE", tag=None):
        return self.put("circle", layer, tag, center=self.pt((x, y)), radius=r*self.factor)

    def arc(self, x, y, r, a, b, layer="FINE", tag=None):
        return self.put("arc", layer, tag, center=self.pt((x, y)), radius=r*self.factor,
                        start_angle=a, end_angle=b)

    def fill(self, pts, layer="SHADE", tag=None, *, pitch=None, angle=0):
        pattern = {"pattern": "SOLID"} if pitch is None else {
            "pattern": "ANSI31", "scale": pitch*self.s/3.175, "angle": angle}
        return self.put("pattern_hatch", layer, tag, rings=[[self.pt(p) for p in pts]], **pattern)

    def cut(self, pts, tag=None, pitch=2.4, angle=0, layer="CUT"):
        self.fill(pts, pitch=pitch, angle=angle)
        return self.loop(pts, layer, tag)

    def text(self, x, y, t, h=3, layer="NOTE", align="MIDDLE_CENTER", tag=None):
        # LEFT and RIGHT are baseline alignments. y is always the optical centre.
        p = self.pt((x, y))
        if align != "MIDDLE_CENTER":
            p[1] -= h*self.s/2
        return self.put("text", layer, tag, insert=p, text=str(t), height=h*self.s, align=align)

    def caption(self, x, y, title, width=46):
        self.text(x, y, title, 3.2, "KEY")
        a, b = x - width*self.s/2, y - 5*self.s
        self.line((a, b), (a + width*self.s, b), "GUIDE")
        self.line((a, b - self.s), (a + width*self.s, b - self.s), "MUTE")

    def note(self, target, elbow, t, right=True, tag=None):
        """Direct label with a short horizontal landing away from the object."""
        dx = self.s * (5 if right else -5)
        x, y = elbow
        self.path([target, elbow, (x+dx, y)], "GUIDE")
        self.text(x+dx*1.4, y, t, 2.75, "NOTE", "LEFT" if right else "RIGHT", tag)

    def dim(self, a, b, at, *, vertical=False, tag=None, display=None):
        i = int(vertical)
        base = (at, a[1]) if vertical else (a[0], at)
        opts = {"display": display} if display else {}
        return self.put("linear_dimension", "DIM", tag, start=self.pt(a), end=self.pt(b),
                        expected=abs(b[i]-a[i]), angle=90*i, base=self.pt(base), **opts)

    def chain(self, tag, values, edge, at, total=None, *, vertical=False):
        def point(v):
            return (edge, v) if vertical else (v, edge)

        ids = [self.dim(point(a), point(b), at, vertical=vertical, tag=f"{tag}.{i+1}")
               for i, (a, b) in enumerate(zip(values, values[1:]))]
        chain = {"id": f"{self.prefix}.{tag}", "dimensions": ids}
        if total is not None:
            chain["total"] = self.dim(point(values[0]), point(values[-1]), total,
                                      vertical=vertical, tag=tag+".total")
        self.sheet.chains.append(chain)

    def cross(self, x, y, r):
        self.line((x-r, y), (x+r, y), "AXIS")
        self.line((x, y-r), (x, y+r), "AXIS")

    def arrow(self, a, b, layer="MARK", size=2.3):
        x, y = b
        dx, dy = x-a[0], y-a[1]
        k = self.s*size/(dx*dx+dy*dy)**.5
        u, v = k*dx, k*dy
        self.line(a, b, layer)
        self.fill([b, (x-u-.4*v, y-v+.4*u), (x-u+.4*v, y-v-.4*u)], layer)
