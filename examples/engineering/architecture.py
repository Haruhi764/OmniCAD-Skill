"""One original two-storey studio. Plans, elevations and stairs share setting-out data."""
from .sheet import Sheet, box, polar

WIDTH, BAY = 20400, 7600
DEPTH = BAY*3
HALL = (8700, 11700)
RISERS, RISE, TREAD = 12, 150, 300
RUN = (RISERS-1)*TREAD
HALF = RISERS*RISE
STOREY = 2*HALF
FLIGHT, WELL, LANDING = 1500, 200, 1500
STAIR_W = 2*FLIGHT+WELL
STAIR_L = RUN+2*LANDING
FRONT = [(x, x+3000) for x in (900, 4800, 12600, 16500)]
SIDE = [(x, x+2200) for i in range(3) for x in (i*BAY+800, i*BAY+4600)]


def _wall(v, x, y, w, h):
    v.fill(box(x, y, w, h), "KEY")
    v.rect(x, y, w, h, "EDGE")


def _shell(v, upper):
    def strip(point, openings, start, finish, entry=False):
        last = start
        for a, b in openings+[(finish, finish)]:
            if last < a:
                v.fill([point(last, 0), point(a, 0), point(a, 240), point(last, 240)], "KEY")
                v.loop([point(last, 0), point(a, 0), point(a, 240), point(last, 240)])
            if a == b:
                break
            spans = [(a, b)]
            if entry and (a, b) == HALL:
                spans = [(a, a+500), (b-500, b)]
                for x, direction in ((a+500, 1), (b-500, -1)):
                    v.line((x, 120), (x, 1120), "EDGE")
                    v.arc(x, 120, 1000, 0 if direction == 1 else 90, 90 if direction == 1 else 180)
            for left, right in spans:
                for offset in (60, 180):
                    v.line(point(left, offset), point(right, offset), "GLASS")
                if right-left > 1000:
                    c = (left+right)/2
                    v.line(point(c, 0), point(c, 240))
            last = b

    strip(lambda a, d: (a, d), sorted(FRONT+[HALL]), 0, WIDTH, not upper)
    strip(lambda a, d: (a, DEPTH-d), sorted(FRONT+[HALL]), 0, WIDTH)
    for x, sign in ((0, 1), (WIDTH, -1)):
        strip(lambda a, d: (x+sign*d, a), SIDE, 240, DEPTH-240)
        for i in (1, 2):
            _wall(v, 240 if sign == 1 else 11850, i*BAY-75, 8310, 150)
        jamb = 8550 if sign == 1 else 11850
        bottom = 240
        for i in range(3):
            y = i*BAY+(500 if i == 2 else 1000)
            _wall(v, min(jamb, jamb+sign*150), bottom, 150, y-bottom)
            v.line((jamb, y), (jamb-sign*1050, y), "EDGE")
            v.arc(jamb, y, 1050, 90 if sign == 1 else 0, 180 if sign == 1 else 90)
            bottom = y+1050
        _wall(v, min(jamb, jamb+sign*150), bottom, 150, DEPTH-240-bottom)


def _stair_plan(v, x, y, detailed=False, down=False):
    v.rect(x, y, STAIR_W, STAIR_L, "EDGE", "stair")
    a, b = y+LANDING, y+LANDING+RUN
    for i in range(RISERS):
        for j in range(2):
            left = x+j*(FLIGHT+WELL)
            z = a+i*TREAD
            v.line((left, z), (left+FLIGHT, z), "FINE", f"riser.{j}.{i}")
    v.rect(x+FLIGHT, a, WELL, RUN, "EDGE", "well")
    u, w = x+FLIGHT/2, x+STAIR_W-FLIGHT/2
    if down:
        u, w = w, u
    v.path([(u, a-320), (u, b+600), (w, b+600)], "MARK")
    v.arrow((w, b+600), (w, a-320), size=3 if detailed else 1.7)
    if detailed:
        v.text(u, y+640, "起步", 2.7)
        v.text(w, y+640, "到达", 2.7)
        v.text(x+STAIR_W/2, b+1100, "休息平台", 2.8)
        for n in (0, 3, 6, 9):
            v.text(x+300, a+(n+.5)*TREAD, n+1, 2.5)
            v.text(x+STAIR_W-300, b-(n+.5)*TREAD, n+1+RISERS, 2.5)


def _room(v, x, y, use):
    v.text(x, y+970, use, 2.8, "INK")
    if use in ("设计室", "工作室"):
        for i in (-1, 1):
            for j in (3100, 5400):
                a, b = x+i*1800, y+j
                v.rect(a-900, b-400, 1800, 800, "FINE")
                v.rect(a-310, b+100, 620, 150, "GLASS")
                v.rect(a-290, b-1100, 580, 555, "FINE")
                v.line((a-290, b-970), (a+290, b-970), "MUTE")
        v.rect(x-2950, y+6750, 5900, 500, "FINE")
    elif use == "会议室":
        v.rect(x-1050, y+2600, 2100, 3650, "EDGE")
        for k in (-1, 1):
            for j in range(4):
                v.rect(x+k*1540-265, y+2730+900*j, 530, 560, "FINE")
            v.rect(x-270, y+4170+k*2270, 540, 510, "FINE")
        v.line((x-1750, y+7250), (x+1750, y+7250), "GLASS")
    elif use == "接待厅":
        for i in (-1, 1):
            a = x+i*1820
            v.rect(a-405, y+2650, 810, 2520, "FINE")
            for j in range(1, 3):
                v.line((a-405, y+2650+j*840), (a+405, y+2650+j*840), "FINE")
        v.rect(x-500, y+3070, 1000, 1680, "GLASS")
        v.rect(x-2470, y+6110, 4940, 690, "FINE")
    elif use == "阅览区":
        for off in (-1550, 1550):
            v.rect(x+off-620, y+2420, 1240, 2900, "EDGE")
            for k in (-1, 1):
                for j in (2850, 4220):
                    v.rect(x+off+k*1070-240, y+j, 480, 500, "FINE")
        for i in range(6):
            v.rect(x-3000+i*1000, y+6540, 940, 480, "GLASS")
    elif use == "研讨室":
        for u in (x-1840, x+1840):
            for z in (y+2760, y+5590):
                v.circle(u, z, 720, "EDGE")
                for angle in range(0, 360, 90):
                    a, b = polar(u, z, 1010, angle)
                    v.circle(a, b, 226, "FINE")
    else:
        for off in (-2450, 0, 2450):
            v.rect(x+off-530, y+2700, 1060, 3820, "FINE")
            v.line((x+off, y+2700), (x+off, y+6520), "GLASS")
            for k in range(1, 4):
                v.line((x+off-530, y+2700+k*955), (x+off+530, y+2700+k*955), "FINE")


def offices():
    s = Sheet("A-01", "林窗办公楼平面", "一层与二层", 150, "architecture", ticks=True)
    for level, x in enumerate((30, 223)):
        name = ("一层", "二层")[level]
        v = s.view(f"floor{level+1}", name+"外围护、交通与家具", x, 47)
        _shell(v, level)
        _stair_plan(v, 2800, 15300, down=bool(level))
        v.text(4400, 22080, "下楼" if level else "上楼", 2.5)
        v.text(10200, 10900, "走廊", 2.5, "KEY")
        for i, room in enumerate(("接待厅", "会议室") if not level else ("阅览区", "研讨室")):
            _room(v, 4400, i*BAY, room)
        for i, room in enumerate(("设计室" if not level else "工作室", "工作室", "资料室")):
            _room(v, 16000, i*BAY, room)
        v.chain("width", [0, *HALL, WIDTH], 0, -1550, -3150)
        v.chain("depth", [0, BAY, 2*BAY, DEPTH], 0, -1550, -3150, vertical=True)
        v.caption(10200, -4970, name+"平面", 45)
        if not level:
            v.arrow((10200, -975), (10200, -90))
    n = s.view("north", "共同朝向", 193, 204)
    n.text(0, 2670, "北", 3.1, "KEY")
    n.circle(0, 0, 990, "FINE")
    n.fill([(0, 1700), (0, -370), (-480, -720)], "KEY")
    n.path([(0, 1700), (480, -720), (0, -370)], "FINE")
    return s.job()


def _tree(v, x, y, radius):
    v.path([(x-65, y), (x-65, y+1270), (x-530, y+1960)], "GUIDE")
    v.path([(x+65, y), (x+65, y+1590), (x+450, y+2100)], "GUIDE")
    v.loop([(*polar(x, y+2600, radius*(1 if i % 2 else .86), i*30), .34)
            for i in range(12)], "MUTE")


def _window(v, a, b, z, entry, tag):
    sill = z+(0 if entry else 900)
    top = z+2900
    v.rect(a, sill, b-a, top-sill, "EDGE", tag)
    v.rect(a+70, sill+70, b-a-140, top-sill-140, "FINE")
    v.line((a+70, top-570), (b-70, top-570))
    axes = [a+500, (a+b)/2, b-500] if entry else [(a+b)/2]
    for x in axes:
        v.line((x, sill+70), (x, top-70))
    if entry:
        for x in ((a+b)/2-95, (a+b)/2+95):
            v.line((x, 860), (x, 1290), "MARK")
    else:
        for d in (0, 180):
            v.line((a+280+d, top-1430), (a+790+d, top-820), "GLASS")
        v.line((a-100, sill-70), (b+100, sill-70), "EDGE")


def elevations():
    s = Sheet("A-02", "林窗办公楼立面", "南向入口与东侧窗带", 100, "architecture", ticks=True)
    for front, ox, oy in ((True, 74, 139), (False, 62, 21)):
        face = "南" if front else "东"
        v = s.view("south" if front else "east", face+"立面开口、挑檐及楼层", ox, oy)
        length, roof = (WIDTH if front else DEPTH), 2*STOREY+900
        openings = sorted(FRONT+[HALL]) if front else SIDE
        v.rect(0, 0, length, roof, "CUT", "wall")
        for z in (STOREY, 2*STOREY, roof-160):
            v.line((0, z), (length, z))
        if not front:
            v.line((0, 450), (length, 450))
        if front:
            v.line((0, 450), (HALL[0], 450))
            v.line((HALL[1], 450), (length, 450))
            v.rect(8260, 3080, 3880, 230, "KEY", "canopy")
            for p in (8280, 12120):
                v.line((p, 3310), (p, roof-160), "GLASS")
        for j in range(2):
            z = j*STOREY
            for i, (a, b) in enumerate(openings):
                _window(v, a, b, z, front and i == 2 and j == 0, f"window.{j}.{i}")
            v.fill(box(0, z+STOREY-160, length, 160), "SHADE")
        v.line((length, 0), (length+5000, 0), "CUT")
        for i in range(int(length/480)+10):
            v.line((480*i, -220), (480*i+220, 0), "MUTE")
        _tree(v, length+2680, 0, 1490 if front else 1830)
        v.chain("storeys", [0, STOREY, 2*STOREY], 0, -1410, vertical=True)
        v.dim((0, 0), (0, roof), -2750, vertical=True, tag="height")
        if front:
            v.chain("bays", [0, *HALL, length], roof, roof+1220)
        else:
            v.chain("bays", [0, BAY, 2*BAY, length], roof, roof+1220)
        for z, label in ((roof, "女儿墙"), (2*STOREY, "屋面")):
            v.line((length, z), (length+1620, z), "GUIDE")
            v.text(length+1910, z, label, 2.65, "NOTE", "LEFT")
        v.caption(length/2, -1190, face+"立面", 41)
    return s.job()


def _flight(x, z, direction):
    path = [(x, z)]
    for i in range(RISERS):
        z += RISE
        path.append((x, z))
        if i < RISERS-1:
            x += direction*TREAD
            path.append((x, z))
    return path


def staircase():
    s = Sheet("A-03", "林窗办公楼折返楼梯", "首层至二层", 35, "architecture", ticks=True)
    v = s.view("section", "近侧梯段剖切与后侧梯段投影", 74, 58)
    start, end = -LANDING, RUN+LANDING
    v.cut([(start, 0), *_flight(0, 0, 1), (end, HALF), (end, HALF-180),
           (RUN, HALF-180), (0, -180), (start, -180)], "lower", 2)
    v.path(_flight(RUN, HALF, -1)+[(start, STOREY), (start, STOREY-180),
                                   (0, STOREY-180), (RUN, HALF)], "EDGE", "upper")
    for flight, (x, z, sign) in enumerate(((0, 0, 1), (RUN, HALF, -1))):
        for i in (0, 3, 6, 9, 11):
            u, w = x+sign*i*TREAD, z+(i+1)*RISE
            v.line((u, w), (u, w+900), "FINE")
        for h, layer in ((900, "KEY"), (475, "FINE")):
            v.line((x, z+RISE+h), (x+sign*RUN, z+HALF+h), layer)
        if flight:
            v.line((start, STOREY+900), (0, STOREY+900), "KEY")
            for dx in (-1350, -680):
                v.line((dx, STOREY), (dx, STOREY+900))
    v.line((RUN, HALF+900), (end, HALF+900), "KEY")
    for dx in (680, 1350):
        v.line((RUN+dx, HALF), (RUN+dx, HALF+900))
    for height in (0, STOREY):
        v.text(-875, height+295, "一层" if not height else "二层", 2.8, "INK")
    v.text(RUN+350, HALF+310, "平台", 2.6, "INK")
    v.dim((start, 0), (start, STOREY), start-490, vertical=True, tag="floor",
          display=f"2 × {RISERS} × {RISE} = <>")
    v.dim((end, HALF), (end, HALF-180), end+495, vertical=True, tag="slab")
    v.dim((0, -180), (RUN, HALF-180), -665, tag="going",
          display=f"{RISERS-1} × {TREAD} = <>")
    v.caption(1650, -1450, "折返楼梯剖面", 55)

    p = s.view("plan", "梯井、平台与连续上行路径", 264, 30)
    _stair_plan(p, 0, 0, True)
    p.chain("length", [0, LANDING, LANDING+RUN, STAIR_L], 0, -400, -800, vertical=True)
    p.dim((0, STAIR_L), (STAIR_W, STAIR_L), STAIR_L+440, tag="width")
    p.dim((0, 0), (FLIGHT, 0), -355, tag="flight")
    p.dim((FLIGHT+WELL, 0), (STAIR_W, 0), -355, tag="return")
    p.caption(STAIR_W/2, -745, "梯段平面", 47)
    return s.job()
