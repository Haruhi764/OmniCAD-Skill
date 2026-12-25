"""A two-radius waterfront walk, with native semicircular edges and spline contours."""
from .sheet import Sheet, polar


def _crown(v, x, y, r):
    v.loop([(*polar(x, y, r*(.86 if i % 2 else 1), i*30), .21) for i in range(12)], "GUIDE")
    v.circle(x, y, r*.14, "FINE")
    for angle in (45, 165, 285):
        v.line(polar(x, y, r*.17, angle), polar(x, y, r*.67, angle), "MUTE")


def waterfront():
    s = Sheet("L-01", "云塘环湖步道", "双圆心放样与亲水平台", 200, "civil", ticks=True)
    v = s.view("walk", "半圆、直道及径向分缝", 118, 111)
    length, inner, outer = 30000, 10000, 14000
    for r, layer in ((inner, "CUT"), (inner+400, "GLASS"), (outer-400, "GLASS"), (outer, "CUT")):
        v.loop([(0, r, 1), (0, -r), (length, -r, 1), (length, r)], layer, f"edge{r}")
    for x, a in ((0, 90), (length, -90)):
        v.cross(x, 0, 800)
        for angle in range(a, a+181, 10):
            v.line(polar(x, 0, inner+400, angle), polar(x, 0, outer-400, angle), "MUTE")
    for sign in (1, -1):
        for x in range(2000, length, 2000):
            v.line((x, sign*(inner+400)), (x, sign*(outer-400)), "MUTE")
    v.note(polar(0, 0, inner, 135), (-3750, 3900), "R10000")
    v.note(polar(length, 0, outer, 40), (length+12600, 14100), "R14000")
    v.note((length/2, outer), (length/2-1800, 17800), f"步道宽 {outer-inner}", False, "path_width")
    v.dim((-outer, 0), (length+outer, 0), -18700, tag="overall")
    v.dim((0, outer), (length, outer), 22200, tag="straight")

    b = s.view("decks", "南北观景平台与踏面", 118, 111)
    for i, (x, sign) in enumerate(((7600, 1), (22700, -1))):
        b.path([(x-3000, sign*inner), (x-3000, sign*6200), (x-2400, sign*5600),
                (x+2400, sign*5600), (x+3000, sign*6200), (x+3000, sign*inner)], "EDGE", f"deck{i}")
        for y in (6200, 6750, 7300, 7850, 8400, 8950, 9500):
            b.line((x-3000, sign*y), (x+3000, sign*y), "MUTE")
        for dx in (-2580, 2580):
            for dy in (6480, 9220):
                b.circle(x+dx, sign*dy, 130, "KEY")
        if i == 0:
            b.dim((x-2400, 5600), (x+2400, 5600), 3350, tag="frontage")
        b.text(x, sign*(1580 if not i else 4120), "北平台" if i == 0 else "南平台", 2.85)
    w = s.view("bank", "水面、种植与岛岸样条", 118, 111)
    w.text(13400, -2320, "云  塘", 4.2, "KEY")
    for x, y in ((-4250, -3280), (2840, -5220), (11800, 1690), (29750, 4600), (34600, -3590)):
        for k in range(3):
            w.line((x+k*310, y-420*k), (x+2360-k*310, y-420*k), "GLASS")
    for j, off in enumerate((0, 420)):
        points = [(14600, 4200+off), (17500, 6450+off), (22000, 7140+off),
                  (26200, 5650+off), (27600+off, 2440), (24300, 1150-off),
                  (20600, 1700-off), (17100, 1870-off), (14600, 4200+off)]
        w.put("spline", "GLASS" if j else "FINE", f"island{j}", points=[w.pt(p) for p in points])
    for x, y, r in ((17500, 4150, 1120), (20400, 4910, 1650), (22850, 3400, 1190),
                    (24900, 4090, 850)):
        _crown(w, x, y, r)
    for x, y, r in ((-16200, 3800, 1260), (-14100, 8480, 1590), (-11200, 12300, 1440),
                    (-8550, 14300, 1190), (-6400, 16800, 1510), (3550, 16800, 1250),
                    (20100, 16600, 1240), (23750, 17350, 1630), (27600, 16180, 1110),
                    (34600, 15300, 1350), (37300, 14500, 1190), (38700, -13500, 1180),
                    (35100, -15750, 1420), (18250, -16000, 1030), (14300, -16200, 1550),
                    (-3800, -16250, 1090), (-8370, -13700, 1190), (-11650, -11160, 1350)):
        _crown(w, x, y, r)
    w.fill([(-16800, 21100), (-17800, 17100), (-16800, 17600)], "KEY")
    w.path([(-16800, 21100), (-15800, 17100), (-16800, 17600)], "EDGE")
    w.text(-16800, 22400, "北", 3, "INK")
    return s.job()
