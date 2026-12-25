"""Steelwork and fabrication shop examples."""
from .sheet import Sheet, box, polar


def column_base():
    s = Sheet("S-01", "方钢管柱脚构造", "外露柱脚与四角锚固", 5, "architecture")
    v = s.view("front", "柱脚正面与前排锚杆剖切", 99, 115)
    p = s.view("plan", "底板、螺母及加劲板平面", 282, 117)
    v.rect(-320, 0, 640, 32, "CUT", "plate")
    v.rect(-320, -25, 640, 25, "EDGE", "grout")
    for start, end in ((-320, -264), (-236, 236), (264, 320)):
        v.fill(box(start, -25, end-start, 25), pitch=1.4, angle=90)
    v.path([(-400, -375), (-400, -25), (400, -25), (400, -375),
            (30, -375), (8, -360), (-8, -390), (-30, -375), (-400, -375)], "CUT", "footing")
    # The foundation hatch follows the rods and anchor plates without covering them.
    boundary = [(-400, -25)]
    for i, x in enumerate((-250, 250)):
        rod = [(x-14, -25), (x-14, -290), (x-45, -290), (x-45, -308),
               (x-14, -308), (x-14, -332), (x+14, -332), (x+14, -308),
               (x+45, -308), (x+45, -290), (x+14, -290), (x+14, -25)]
        boundary += rod
        v.path(rod, "EDGE", f"anchor{i}")
        for side in (x-14, x+14):
            v.line((side, -25), (side, 0), "EDGE")
        v.line((x-14, -290), (x+14, -290))
        v.line((x-14, -308), (x+14, -308))
        v.line((x, -348), (x, 100), "AXIS")
        v.rect(x-32, 32, 64, 7, "EDGE")
        v.loop([(x-26, 39), (x+26, 39), (x+26, 60), (x+20, 65),
                (x-20, 65), (x-26, 60)], "EDGE")
        for u in (-14, 14):
            v.line((x+u, 39), (x+u, 65))
        v.rect(x-14, 65, 28, 17, "EDGE")
    boundary += [(400, -25), (400, -375), (30, -375), (8, -360),
                 (-8, -390), (-30, -375), (-400, -375)]
    v.fill(boundary, pitch=3.5)
    v.path([(-130, 32), (-130, 424), (-15, 424), (0, 442),
            (14, 406), (24, 424), (130, 424), (130, 32)], "CUT", "post")
    v.rect(-8, 32, 16, 240, "EDGE", "web")
    for sign in (-1, 1):
        v.path([(130*sign, 272), (152*sign, 272), (205*sign, 60), (205*sign, 32)], "EDGE")
        v.line((116*sign, 32), (116*sign, 424), "MUTE")
    v.dim((-130, 424), (130, 424), 512, tag="post_width")
    v.dim((-320, 0), (-320, 32), -390, vertical=True, tag="thickness")
    v.dim((-400, -375), (400, -375), -442, tag="foundation")
    v.note((-166, 216), (-260, 295), "加劲板", False)
    v.note((130, 315), (220, 383), "方钢管")
    v.note((250, 65), (303, 140), "锚杆")
    v.caption(0, -508, "柱脚立面", 44)

    p.rect(-320, -280, 640, 560, "CUT", "plate")
    for a in (130, 116):
        p.rect(-a, -a, 2*a, 2*a, "EDGE", f"tube{a}")
    for i, (x, y) in enumerate(((-250, -210), (250, -210), (-250, 210), (250, 210))):
        p.circle(x, y, 32, "FINE", f"washer{i}")
        p.loop([polar(x, y, 26, j*60) for j in range(6)], "EDGE", f"nut{i}")
        p.circle(x, y, 14, "EDGE", f"rod{i}")
        p.cross(x, y, 44)
    for i in (-1, 1):
        u = 130 if i == 1 else -205
        p.rect(u, -8, 75, 16, "EDGE")
        p.rect(-8, u, 16, 75, "EDGE")
    p.cross(0, 0, 241)
    p.chain("width", [-320, -250, 250, 320], 280, 345, 406)
    p.chain("depth", [-280, -210, 210, 280], 320, 381, 438, vertical=True)
    p.note((-250, -224), (-168, -368), "4 × Φ28", tag="rods")
    p.note((8, -205), (91, -368), "板厚 16", tag="stiffener")
    p.caption(0, -518, "柱脚平面", 44)
    return s.job()


def _rack(v, x, y):
    v.rect(x-5050, y-740, 10100, 1480, "EDGE")
    for i in range(5):
        a = x-4800+i*1960
        v.rect(a, y-530, 1760, 1060, "FINE")
        v.line((a, y-530), (a+1760, y+530), "MUTE")
        v.line((a+1760, y-530), (a, y+530), "MUTE")


def _rollers(v, x, y):
    v.rect(x-5200, y-890, 10400, 1780, "EDGE")
    for i in range(-7, 8):
        v.rect(x+i*660-80, y-830, 160, 1660, "FINE")


def _lathe(v, x, y):
    v.path([(x-2450, y-1480), (x+2450, y-1480), (x+2450, y+1480),
            (x-2450, y+1480)], "EDGE")
    v.rect(x-3520, y-1760, 1070, 3520, "EDGE")
    v.rect(x-2450, y-640, 660, 1280, "FINE")
    v.rect(x-1790, y-270, 2350, 540, "GLASS")
    v.rect(x+560, y-610, 1010, 1220, "FINE")
    v.rect(x-560, y-1480, 1120, 960, "FINE")
    v.circle(x, y-990, 265, "FINE")
    v.rect(x+1450, y+1480, 1000, 600, "FINE")


def _mill(v, x, y):
    v.rect(x-2130, y-1670, 4260, 3340, "EDGE")
    v.rect(x-1760, y-1270, 3520, 2540, "FINE")
    for r in (1000, 680, 200):
        v.circle(x, y, r, "GLASS" if r == 680 else "FINE")
    for i in range(6):
        v.circle(*polar(x, y, 830, i*60), 80, "FINE")
    v.rect(x+1150, y-2260, 830, 590, "FINE")


def workshop():
    s = Sheet("P-01", "小件加工车间布置", "加工单元与中部运输通道", 200, "workshop-layout", ticks=True)
    v = s.view("hall", "外墙、门洞及双排柱列", 35, 31)
    w, h = 64000, 33600
    for y in (0, h-300):
        v.fill(box(0, y, w, 300), "KEY")
        v.rect(0, y, w, 300, "EDGE")
    for x in (0, w-300):
        for a in (300, 19200):
            v.fill(box(x, a, 300, 14100), "KEY")
            v.rect(x, a, 300, 14100, "EDGE")
    for i in range(9):
        x = min(max(8000*i, 625), w-625)
        for y in (625, h-625):
            v.fill(box(x-325, y-325, 650, 650), "INK")
    for x in (0, w):
        v.path([(x, 14400), (x, 19200)], "MUTE")
    for x in (16000, 32000, 48000):
        for y in (1250, 20500):
            v.line((x, y), (x, y+11850), "MUTE")
    for y in (14400, 19200):
        for k in range(16):
            v.line((k*4000+440, y), (k*4000+3560, y), "MARK")
    v.text(w/2, 16800, "运输通道", 3.45, "KEY")
    for x in (4200, 19500, 42000, 56800):
        v.arrow((x, 16800), (x+3600, 16800), "MARK", 3.1)
    v.text(1740, 16800, "进料", 2.75, "KEY")
    v.text(w-1740, 16800, "出料", 2.75, "KEY")
    v.chain("grid", list(range(0, w+1, 8000)), h, h+2580, h+5160)
    v.chain("bays", [0, 14400, 19200, h], 0, -2490, -5070, vertical=True)
    t = s.view("cells", "机床、滚道、物料架与工位", 35, 31)
    for row, labels in enumerate((("备料", "车削", "铣削", "装配"), ("料架", "精车", "检验", "包装"))):
        for col, label in enumerate(labels):
            x, y = col*16000+8000, row*19200
            t.text(x, y+(2510 if row else 11890), label, 3.2, "INK")
            b = y+(4650 if not row else 9750)
            if col == 0:
                for k in (-1, 0, 1):
                    _rack(t, x, b+k*2520)
            elif col == 1:
                _lathe(t, x+650, b)
                _lathe(t, x+650, b+(-4300 if row else 4300))
            elif col == 2 and not row:
                for dx in (-3070, 3070):
                    _mill(t, x+dx, b+1750)
            elif col == 2:
                t.rect(x-4640, b-2600, 9280, 3850, "EDGE")
                t.rect(x-3870, b-1970, 7740, 2590, "FINE")
                t.rect(x-770, b-2980, 1540, 4660, "GLASS")
                t.circle(x, b-650, 350, "FINE")
                t.rect(x+3000, b-4130, 1640, 1060, "FINE")
            else:
                _rollers(t, x, b)
                sign = -1 if row else 1
                for dx in (-3470, 0, 3470):
                    c = b+sign*3150
                    t.rect(x+dx-1210, c-840, 2420, 1680, "FINE")
                    t.circle(x+dx, c+sign*1400, 405, "GLASS")
    v.dim((0, 0), (w, 0), -2800, tag="length")
    return s.job()
