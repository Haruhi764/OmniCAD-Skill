"""Fictional transport and water structures. No site levels or performance data."""
from .sheet import Sheet, box


def _pile(v, x, tag, section):
    profile = [(x-600, 0), (x-600, -2020), (x-150, -2020),
               (x, -1840), (x+150, -2200), (x+260, -2020), (x+600, -2020), (x+600, 0)]
    if section:
        v.fill(profile, pitch=3.3, angle=90)
    v.path(profile, "EDGE", tag)
    v.line((x, -1650), (x, -200), "AXIS")


def _seat(v, x, number):
    v.rect(x-670, 7950, 1340, 320, "EDGE", f"pad{number}")
    v.rect(x-500, 8270, 1000, 70, "FINE")
    v.fill(box(x-420, 8340, 840, 140), "KEY", f"bearing{number}")
    v.rect(x-500, 8480, 1000, 70, "FINE")


def abutment():
    s = Sheet("C-01", "溪口桥桥台构造", "横桥向正面与顺桥向剖切", 75, "civil", ticks=True)
    v = s.view("end", "四榀梁、垫石、台身与桩基础", 20, 62)
    girder_axes = (2700, 5700, 8700, 11700)
    for i, x in enumerate(girder_axes):
        _pile(v, x, f"pile{i}", False)
    v.rect(0, 0, 14400, 1500, "CUT", "footing")
    v.loop([(1000, 1500), (13400, 1500), (12800, 6600), (1600, 6600)], "CUT", "stem")
    v.loop([(600, 6950), (950, 6600), (13450, 6600), (13800, 6950),
            (13800, 7950), (600, 7950)], "CUT", "cap")
    for side in (1, -1):
        x = 0 if side == 1 else 14400
        v.path([(x+side*800, 7950), (x+side*800, 10050),
                (x+side*1390, 10050), (x+side*1390, 7950)], "EDGE")
        v.loop([(x, 10450), (x+side*500, 10450), (x+side*330, 10800),
                (x+side*330, 11150), (x, 11150)], "EDGE")
    for i, x in enumerate(girder_axes):
        _seat(v, x, i)
        pts = [(540, 8550), (540, 8750), (190, 8990), (190, 9640),
               (1150, 9860), (1150, 10050)]
        v.loop([(x+a, b) for a, b in pts]+[(x-a, b) for a, b in reversed(pts)],
               "EDGE", f"girder{i}")
        v.line((x, 6600), (x, 10050), "AXIS")
    v.loop([(0, 10050), (14400, 10050), (14400, 10450),
            (7200, 10570), (0, 10450)], "EDGE", "deck")
    v.path([(0, 10320), (7200, 10440), (14400, 10320)], "GLASS")
    v.dim((0, 11150), (14400, 11150), 12120, tag="width")
    v.chain("seats", girder_axes, 6600, 5450)
    v.dim((0, 0), (0, 1500), -960, vertical=True, tag="footing_height")
    v.dim((0, 1500), (600, 7950), -960, vertical=True, tag="stem_height")
    v.dim((0, 0), (14400, 0), -2840, tag="footing_width")
    v.caption(7200, -3890, "横桥向正面", 54)

    p = s.view("long", "桥面接缝、背墙、台帽和承台纵剖", 242, 62)
    for i, x in enumerate((1800, 6600)):
        _pile(p, x, f"pile{i}", True)
    p.cut(box(0, 0, 8400, 1500), "footing", 2.9, angle=90)
    p.cut([(2000, 1500), (5500, 1500), (5500, 6600), (2600, 6600)], "stem", 3.1)
    # The longitudinal cut passes through the first girder.
    top = 10450 + 120*girder_axes[0]/7200
    p.cut([(1100, 6950), (1450, 6600), (5900, 6600), (5900, top),
           (5100, top), (5100, 7950), (1100, 7950)], "back", 2.9, angle=90)
    _seat(p, 3000, 0)
    p.path([(-900, 8550), (4620, 8550), (4620, 10050), (-900, 10050)], "EDGE")
    for z in (8750, 9860):
        p.line((-900, z), (4620, z))
    p.path([(-900, 10050), (4900, 10050), (4900, top), (-900, top)], "EDGE", "deck")
    p.line((-900, top-130), (4900, top-130), "GLASS")
    p.path([(-900, 8550), (-900, 9200), (-1040, 9330), (-760, 9480),
            (-900, 9610), (-900, top)], "FINE")
    p.cut(box(5900, 10050, 3150, top-10050), "approach", 1.9)
    p.line((5900, top-130), (9050, top-130), "GLASS")
    p.path([(5900, 9720), (6890, 9720), (7600, 10050)], "EDGE")
    p.note((5000, top), (6050, 11680), "桥面接缝")
    p.note((5900, 8400), (6650, 9030), "背墙")
    p.note((2580, 8410), (-510, 8310), "支座", False)
    p.note((5500, 4200), (6680, 5280), "台身")
    p.note((7200, 930), (8100, 2670), "承台")
    p.dim((0, 0), (8400, 0), -2840, tag="footing_width")
    p.dim((0, 1500), (1100, 7950), -680, vertical=True, tag="stem_height")
    p.caption(4200, -3890, "顺桥向剖面", 54)
    return s.job()


def trestle():
    s = Sheet("C-02", "河谷输送栈桥", "八跨纵断面与桥面布置", 500, "civil", ticks=True)
    v = s.view("side", "连续八跨桁架、支承与地形线", 25, 175)
    p = s.view("plan", "细长桥面与横向联结", 25, 50)
    span = 21000
    nodes = [span*i for i in range(9)]
    ground = [-12000, -20500, -27900, -32200, -34600, -33000, -27300, -18600, -12900]
    terrain = []
    for i, (x, bottom) in enumerate(zip(nodes, ground)):
        terrain.append((x, bottom))
        if i < 8:
            terrain.extend([(x+6500, (2*bottom+ground[i+1])/3+800),
                            (x+13500, (bottom+2*ground[i+1])/3-450)])
        v.rect(x-2600, bottom-1600, 5200, 1600, "EDGE", f"base{i}")
        v.fill(box(x-2600, bottom-1600, 5200, 1600), pitch=1.45)
        v.loop([(x-1600, bottom), (x+1600, bottom), (x+800, -1600), (x-800, -1600)],
               "EDGE", f"pier{i}")
        v.rect(x-1920, -1600, 3840, 1050, "EDGE")
        v.fill(box(x if not i else x-910, -550, 910 if i in (0, 8) else 1820, 550), "KEY")
        v.text(x, bottom-5650, f"P{i}", 2.75, "KEY")
        if i == 8:
            continue
        v.rect(x, 0, span, 4500, "EDGE", f"span{i}")
        v.line((x, 460), (x+span, 460))
        v.line((x, 4100), (x+span, 4100))
        v.path([(x+j*3500, 4100 if j % 2 else 460) for j in range(7)], "GLASS")
        for j in range(6):
            xp = x+j*3500
            if j:
                v.line((xp, 460), (xp, 4100), "FINE")
            p.line((xp, -1600), (xp, 1600), "FINE")
            p.line((xp, -1300), (xp+3500, 1300), "GLASS")
            p.line((xp, 1300), (xp+3500, -1300), "GLASS")
        p.text(x+span/2, -5720, f"{i+1:02d}", 2.65, "GUIDE")
    v.path(terrain, "GUIDE", "terrain")
    v.chain("bays", nodes, 4500, 12600, 19700)
    v.dim((nodes[-1], 0), (nodes[-1], 4500), 174000, vertical=True, tag="truss_height")
    v.caption(84000, -47600, "纵断面", 38)
    p.rect(0, -1600, nodes[-1], 3200, "CUT", "outline")
    for z in (-1300, 1300):
        p.line((0, z), (nodes[-1], z), "EDGE")
    p.dim((0, 1600), (nodes[-1], 1600), 8400, tag="length")
    p.dim((nodes[-1], -1600), (nodes[-1], 1600), 174000, vertical=True, tag="width")
    p.caption(84000, -14600, "桥面平面", 44)
    return s.job()


def culvert():
    s = Sheet("W-01", "双孔排水箱涵", "标准段横断面与进出水口", 50, "civil", ticks=True)
    v = s.view("section", "两孔腋角、底板与垫层", 25, 86)
    p = s.view("plan", "墙身平切与两端翼墙", 209, 53)
    width, length, flare = 7650, 5400, 750
    bounds = [0, 600, 3600, 4050, 7050, width]
    rings = [box(0, 0, width, 4200)]
    v.loop(rings[0], "CUT", "shell")
    for j, x in enumerate((600, 4050)):
        opening = [(x, 600), (x+3000, 600), (x+3000, 3250), (x+2650, 3600),
                   (x+350, 3600), (x, 3250)]
        v.loop(opening, "CUT", f"opening{j}")
        rings.append(opening)
        v.text(x+1500, 2070, ("左孔", "右孔")[j], 3.1, "KEY")
    v.put("pattern_hatch", "SHADE", "concrete", pattern="ANSI31", scale=38,
          rings=[[v.pt(a) for a in ring] for ring in rings])
    v.cut(box(0, -180, width, 180), "bed", 1.8, angle=90, layer="EDGE")
    v.chain("bays", bounds, 4200, 4930, 5510)
    v.chain("height", [0, 600, 3600, 4200], 0, -530, -1030, vertical=True)
    v.note((1300, -90), (2480, -920), "垫层")
    v.caption(width/2, -2120, "标准段横断面", 62)

    for i, (a, b) in enumerate(zip(bounds[::2], bounds[1::2])):
        p.cut(box(a, 0, b-a, length), f"wall{i}", 2.4)
    for x in (600, 4050):
        p.arrow((x+1500, 560), (x+1500, length-560), "GLASS", 3.5)
        p.text(x+990, length/2, "水流", 2.7, "KEY")
    for side in (0, 1):
        y = side*length
        sign = 1 if side else -1
        end = y+sign*1500
        for x, offset in ((0, -flare), (width-600, flare)):
            p.cut([(x, y), (x+600, y), (x+600+offset, end), (x+offset, end)],
                  f"wing{side}.{x}", 2.4)
        p.line((600-flare, end), (width-600+flare, end), "EDGE")
        for x in (600, 4050):
            p.line((x, y), (x+3000, y), "FINE")
        p.text(width/2, y+sign*820, "出口" if side else "入口", 3.1)
    p.dim((width, 0), (width, length), width+770, vertical=True, tag="length")
    p.dim((-flare, length+1500), (width+flare, length+1500), length+2140, tag="mouth")
    p.caption(width/2, -2120, "墙身平面", 45)
    return s.job()
