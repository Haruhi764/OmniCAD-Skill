"""Machined parts. Dimensions and section cuts refer to the same nominal solids."""
from itertools import accumulate
from math import acos, pi, sin, sqrt, tan

from .sheet import Sheet, box, polar


def capsule(left, right, y, r):
    """CCW slot given overall limits. Bulges belong to the outgoing arcs."""
    return [(left+r, y+r, 1), (left+r, y-r), (right-r, y-r, 1), (right-r, y+r)]


def rocker():
    s = Sheet("M-01", "双轮毂摇臂", "孔心连线纵剖", 1, "mechanical")
    a, b = 52, 35
    span = 198
    v = s.view("face", "外公切线、轮毂与减重孔", 93, 151)
    angle = acos((a-b)/span)
    nx, ny = (a-b)/span, sin(angle)
    v.loop([(a*nx, a*ny, tan((pi-angle)/2)), (a*nx, -a*ny),
            (span+b*nx, -b*ny, tan(angle/2)), (span+b*nx, b*ny)], "CUT", "envelope")
    hubs = [(0, 42, 22, 21), (span, 28, 15, 17)]
    for i, (x, hub, hole, _) in enumerate(hubs):
        v.circle(x, 0, hub, "EDGE", f"hub{i}")
        v.circle(x, 0, hole, "EDGE", f"bore{i}")
        v.circle(x, 0, hole+1.5, "FINE", f"chamfer{i}")
        v.line((x, -hub-5), (x, hub+5), "AXIS")
    v.line((-a-5, 0), (span+b+5, 0), "AXIS")
    v.loop(capsule(64, 148, 0, 10), "EDGE", "slot")
    for x in (74, 138):
        v.line((x, -14), (x, 14), "AXIS")
    # At x=span the small arc has already ended. Intersect the centreline
    # with nx*x + ny*y = a to avoid a floating witness on a fictitious pole.
    v.dim((0, a), (span, b/ny), 71, tag="pitch")
    v.note(polar(0, 0, 22, 142), (-51, 44), "通孔 Φ44", False, "big")
    v.note(polar(0, 0, 42, 212), (-51, -42), "轮毂 Φ84", False)
    v.note(polar(span, 0, 15, 38), (239, 36), "通孔 Φ30", tag="small")
    v.note(polar(span, 0, 28, -34), (239, -33), "轮毂 Φ56")
    v.note((119, -10), (142, -52), "长圆通孔 84 × 20", tag="slot_note")
    v.note((a*nx, a*ny), (19, 59), "R52")
    v.note((span+b*nx, b*ny), (210, 51), "R35")
    v.caption(99, -57, "正视图", 36)

    p = s.view("cut", "通孔倒角及凸台厚度", 93, 47)
    web = 11
    # Traverse at y=0. Leave the two bore intervals and the whole slot empty.
    for i, (x, hub, hole, thick) in enumerate(hubs):
        for sign in (-1, 1):
            far = {-1: -a if i == 0 else 148, 1: 64 if i == 0 else span+b}[sign]
            end = sign*(far-x)
            pts = [(hole, thick-1.5), (hole+1.5, thick), (hub, thick), (hub, web),
                   (end, web), (end, -web), (hub, -web), (hub, -thick),
                   (hole+1.5, -thick), (hole, -thick+1.5)]
            p.cut([(x+sign*u, z) for u, z in pts], f"rib{i}.{sign}", 2.1)
        p.line((x, -thick-5), (x, thick+5), "AXIS")
    p.dim((-42, -21), (-42, 21), -68, vertical=True, tag="thick_a")
    p.dim((226, -17), (226, 17), 249, vertical=True, tag="thick_b")
    p.dim((64, -web), (64, web), 80, vertical=True, tag="web")
    p.dim((64, -web), (148, -web), -26, tag="slot_length")
    p.caption(99, -36, "中心纵剖", 40)
    return s.job()


def tubesheet():
    s = Sheet("M-02", "双区换热管板", "三角排列与周边孔系", 5, "mechanical")
    v = s.view("plate", "管孔阵列、隔带与螺栓孔", 124, 119)
    cut = s.view("cut", "竖向直径剖切", 249, 119)
    for r, layer in [(480, "CUT"), (414, "EDGE"), (397, "FINE")]:
        v.circle(0, 0, r, layer, f"rim{r}")
    for i in range(24):
        x, y = polar(0, 0, 440, i*15)
        v.circle(x, y, 11, "EDGE", f"bolt{i}")
        v.cross(x, y, 17)
    pitch, tube, limit = 40, 12.5, 372
    dy = pitch*sqrt(3)/2
    through = [(-440, 11), (440, 11)]
    count = 0
    for row in range(-10, 11):
        if not row:  # two passes separated by a solid ligament
            continue
        y = row*dy
        for col in range(-10, 11):
            x = pitch*(col+.5*(row % 2))
            if x*x+y*y > limit**2:
                continue
            v.circle(x, y, tube, "FINE", f"tube.{row}.{col}")
            count += 1
            if x == 0:
                through.append((y, tube))
    for y in (-10, 10):
        v.line((-388, y), (388, y), "GLASS")
    v.line((0, -495), (0, 495), "AXIS")
    v.text(0, 521, "A", 3.5, "MARK")
    v.text(0, -521, "A", 3.5, "MARK")
    v.dim((-480, 0), (480, 0), -550, tag="outside", display="%%c<>")
    # Section at x=0. Only the even rows intersect the section plane.
    bottom = -480
    for i, (y, r) in enumerate(sorted(through) + [(480, 0)]):
        top = y-r
        pts = box(0, bottom, 70, top-bottom)
        for sign in (1, -1):
            lo, hi = sorted((sign*397, sign*414))
            if bottom < lo < hi < top:
                pts.extend([(0, hi), (5, hi), (5, lo), (0, lo)])
        cut.cut(pts, f"land{i}", 1.8, layer="EDGE")
        if r:
            cut.line((-10, y), (80, y), "AXIS")
        bottom = y+r
    cut.dim((0, 480), (70, 480), 536, tag="plate_thickness")
    cut.caption(35, -534, "A - A", 21)
    t = s.view("schedule", "由有效孔位生成的孔表", 290, 194)
    t.text(0, 0, "孔系明细", 4, "KEY", "LEFT")
    t.line((0, -44), (442, -44), "KEY")
    rows = [("管孔", f"{count} × Φ{2*tube:g}"), ("中心距", f"{pitch}"),
            ("螺栓孔", "24 × Φ22"), ("分布圆", "Φ880"), ("环槽外径", "Φ828"),
            ("环槽内径", "Φ794"), ("槽深", "5")]
    for i, (label, val) in enumerate(rows):
        y = -88-i*83
        t.text(0, y, label, 2.85, "NOTE", "LEFT")
        t.text(442, y, val, 3.15, "INK", "RIGHT", f"value{i}")
        t.line((0, y-41), (442, y-41), "MUTE")
    t.text(0, -697, "上下两区镜像布孔", 2.7, "GUIDE", "LEFT")
    return s.job()


def clamp_rail():
    s = Sheet("M-03", "分段夹具定位排", "十六联夹块与通长底座", 2, "mechanical")
    widths = [36, 42, 40, 46, 36, 48, 40, 38]
    limits = list(accumulate(widths+widths[::-1], initial=0))
    plan = s.view("plan", "连续夹块分界与沉孔定位", 30, 140)
    front = s.view("front", "夹块台阶及底座", 30, 36)
    length = limits[-1]
    plan.rect(0, 0, length, 128, "CUT", "envelope")
    front.rect(0, 0, length, 36, "CUT", "rail")
    front.line((0, 9), (length, 9), "FINE")
    front.line((0, 29), (length, 29), "FINE")
    for i, (a, b) in enumerate(zip(limits, limits[1:])):
        c = (a+b)/2
        if i:
            plan.line((a, 0), (a, 128), "EDGE", f"joint{i}")
        for y in (26, 102):
            plan.circle(c, y, 9, "FINE", f"recess{i}.{y}")
            plan.circle(c, y, 5, "EDGE", f"bore{i}.{y}")
            plan.cross(c, y, 12)
        plan.rect(a+4, 49, b-a-8, 30, "GLASS")
        plan.text(c, 64, f"{i+1:02d}", 2.5, "INK")
        # Neighbouring blocks share a single seam.
        front.path([(a, 36), (a, 77), (a+4, 77), (a+4, 89),
                    (b-4, 89), (b-4, 77), (b, 77)], "EDGE", f"jaw{i}")
        front.line((a, 69), (b, 69), "FINE")
        front.circle(c, 52, 6, "EDGE", f"pin{i}")
        front.cross(c, 52, 9)
        front.line((a+4, 82), (b-4, 82), "GLASS")
    front.line((length, 77), (length, 36), "EDGE")
    plan.chain("width", limits, 128, 153, 176)
    plan.dim((0, 0), (0, 128), -24, vertical=True, tag="depth")
    plan.dim((length, 26), (length, 102), length+24, vertical=True, tag="rows")
    plan.caption(length/2, -30, "夹块平面", 44)
    plan.note(((limits[2]+limits[3])/2, 21), (122, -29), "32 × Φ10", tag="through")
    plan.note(((limits[13]+limits[14])/2, 17), (569, -29), "沉孔 Φ18")
    front.chain("height", [0, 36, 77], 0, -24, vertical=True)
    front.dim((length, 0), (length-4, 89), length+24, vertical=True, tag="overall")
    front.dim((0, 0), (length, 0), -24, tag="length")
    front.caption(length/2, -49, "正立面", 40)
    return s.job()
