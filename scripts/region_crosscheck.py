"""Independent DXF region oracles. All files stay in .local/evidence/region-oracle.

1. --prepare PLAN [--seed N] constructs and freezes expected answers without
   importing the target. GEOS is used exclusively on straight polygons.
2. --run NAME --from-plan PLAN [--case ID ...] executes that corpus. Every
   discrepancy is written, including critical and policy cases. Exit 1 on any
   discrepancy, 2 if source files changed during execution. Never overwrites.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from fractions import Fraction as F
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import platform
import random
import re
import time


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local/evidence/region-oracle'
TARGETS = ('regions', 'primitives', 'topology_entities', 'topology_geometry', 'spatial')
SEED = 341903
OPS = ('contains', 'hits', 'hits_box')


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def save(path, val):
    with path.open('x', encoding='utf-8') as f:
        json.dump(val, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write('\n')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint():
    return {name: digest(ROOT / f'src/saturncad/{name}.py') for name in TARGETS}


def directory(name):
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}', name):
        raise ValueError('Use a new local run name (letters, digits, dash, underscore)')
    folder = OUT / name
    if not folder.resolve().is_relative_to(OUT.resolve()):
        raise ValueError('Run directory outside evidence root')
    return folder


def sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def det(a, b):
    return a[0] * b[1] - a[1] * b[0]


def at(a, b, t):
    return a[0] + (b[0]-a[0])*t, a[1] + (b[1]-a[1])*t


def sides(points):
    return zip(points, points[1:] + points[:1])


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def reverse(ring):
    return [(ring[i][0], ring[i][1], -ring[i-1][2] if len(ring[i-1]) == 3 else 0.)
            for i in reversed(range(len(ring)))]


def orient(ring, turn, flip):
    shape = reverse(ring) if flip else ring
    k = turn % len(shape)
    return shape[k:] + shape[:k]


def query(op, args, expected, basis, tier='strict', **extra):
    return dict(op=op, args=args, expected=expected, basis=basis, tier=tier, **extra)


def scene(tag, tol, rings=None, native=None, precision=None, pattern='SOLID'):
    return dict(tag=tag, tol=tol, precision=tol if precision is None else precision,
                rings=rings, native=native, pattern=pattern, queries=[])


def validation(s, answer, basis, tier='strict', *, front=None):
    # Direct ring checks operate only after the primitive's structural checks.
    if answer is not None:
        s['queries'].append(query('check_rings', [], answer, basis, tier))
    s['queries'].append(query('validate', [], answer if front is None else front, basis, tier))


def check_polygon(rings, tol):
    """GEOS linear reference. Only the outer ring must contain every child."""
    contours = [Polygon([p[:2] for p in ring]) for ring in rings]
    if any(not p.is_valid or not p.exterior.is_simple for p in contours):
        return False
    for i, polygon in enumerate(contours):
        if i and not contours[0].contains(polygon):
            return False
        for other in contours[:i]:
            if polygon.boundary.distance(other.boundary) <= tol:
                return False
        lines = [LineString([a[:2], b[:2]]) for a, b in sides(rings[i])]
        for j, edge in enumerate(lines):
            for k in range(j+2, len(lines)):
                if j == 0 and k == len(lines)-1:
                    continue
                if edge.distance(lines[k]) <= tol:
                    return False
    return True


class Straight:
    """Parity by GEOS symmetric difference, clearance by Euclidean distance."""
    def __init__(self, rings, tol):
        shapes = [Polygon([v[:2] for v in ring]) for ring in rings]
        poly = shapes[0]
        for p in shapes[1:]:
            poly = poly.symmetric_difference(p)
        if not poly.is_valid or poly.is_empty:
            raise ValueError('Invalid reference polygon')
        self.poly, self.border, self.tol = poly, poly.boundary, tol
        self.edges = [(a[:2], b[:2]) for ring in rings for a, b in sides(ring)]

    def point(self, p):
        q = Point(p)
        return bool(self.poly.contains(q) and self.border.distance(q) > self.tol)

    def cuts(self, a, b):
        # Along a straight query the open core can change only when crossing
        # a parallel offset of an edge or a circle of radius tol at a vertex.
        v = sub(b, a)
        length = math.hypot(*v)
        u = (v[0]/length, v[1]/length)
        yield 0.
        yield length
        for p, q in self.edges:
            edge = sub(q, p)
            den = det(edge, u)
            if den:
                d = det(edge, sub(p, a))
                off = self.tol * math.hypot(*edge)
                for t in ((d-off)/den, (d+off)/den):
                    if 0 < t < length:
                        yield t
            delta = sub(p, a)
            h = abs(det(u, delta))
            if h <= self.tol:
                center = dot(delta, u)
                half = math.sqrt((self.tol-h)*(self.tol+h))
                for t in (center-half, center+half):
                    if 0 < t < length:
                        yield t

    def segment(self, a, b):
        if a == b:
            return self.point(a), 'point', None
        line = LineString([a, b])
        if not self.poly.intersects(line):
            return False, 'disjoint', None
        for p in (a, b, at(a, b, .5)):
            if self.point(p):
                return True, 'interior_witness', p
        if self.border.intersection(line).length > 0:
            return True, 'positive_boundary_overlap', None
        length = math.dist(a, b)
        stops = sorted(set(self.cuts(a, b)))
        for s, t in zip(stops, stops[1:]):
            p = at(a, b, (s + t) / (2*length))
            if self.point(p):
                return True, 'clearance_intervals', p
        return False, 'no_clear_interior', None

    def box(self, a, b):
        rect_geom = box(*a, *b)
        shared = self.poly.intersection(rect_geom)
        if not shared.area:
            if shared.length:
                return True, 'positive_boundary_overlap', None
            return False, 'no_positive_area', None
        # A point beyond both tolerances certifies positive-area overlap.
        # Thin positive-area intersections are still logged as policy cases.
        for piece in getattr(shared, 'geoms', [shared]):
            for p in (piece.representative_point(), piece.centroid):
                if (piece.contains(p) and self.poly.contains(p) and rect_geom.contains(p)
                        and min(self.border.distance(p), rect_geom.boundary.distance(p)) > self.tol):
                    return True, 'area_witness', list(p.coords[0])
        return True, 'thin_positive_area', None

    def evaluate(self, op, args):
        if op == 'contains':
            return query(op, args, self.point(*args), 'GEOS strict interior and clearance')
        value, why, witness = (self.segment if op == 'hits' else self.box)(*args)
        tier = 'policy' if why in ('positive_boundary_overlap', 'thin_positive_area') else 'strict'
        return query(op, args, value, 'GEOS ' + why, tier, witness=witness)


def rational(p):
    return F(p[0]), F(p[1])


def segment_min2(a, b):
    """Exact squared minimum radius from the origin on a bounded segment."""
    v = sub(b, a)
    size = dot(v, v)
    if not size or dot(a, v) >= 0:
        return dot(a, a)
    if dot(b, v) <= 0:
        return dot(b, b)
    return det(a, b)**2 / size


def radial_range(op, args, center):
    a = sub(rational(args[0]), center)
    b = sub(rational(args[-1]), center)
    if op == 'hits_box':
        qmin = tuple(max(l, min(0, h)) for l, h in zip(a, b))
        qmax = tuple(max(abs(l), abs(h)) for l, h in zip(a, b))
        return dot(qmin, qmin), dot(qmax, qmax)
    return segment_min2(a, b), max(dot(a, a), dot(b, b))


def shell_query(s, op, args):
    """Entire true radial interval on a connected segment / rectangle / point."""
    center = s['native']['center']
    radii = s['native'].get('active',s['native']['radii'])
    low, high = radial_range(op, args, rational(center))
    tol = F(s['tol'])
    detected, thresholds = False, []
    for i in range(0, len(radii), 2):
        outer = F(radii[i]) - tol
        inner = F(radii[i+1]) + tol if i+1 < len(radii) else None
        thresholds.append(abs(float(outer)-math.sqrt(float(low))))
        if inner is not None:
            thresholds.append(abs(float(inner)-math.sqrt(float(high))))
        if outer > 0 and low < outer**2 and (inner is None or inner < outer and high > inner**2):
            detected = True
    guard = 32 * math.ulp(max(abs(center[0]), abs(center[1]), radii[0]))
    return query(op, args, detected, 'exact rational squared radial interval',
                 'critical' if min(thresholds) <= guard else 'strict',
                 range2=[float(low), float(high)], margin=min(thresholds))


def cap_query(op, args, center, normal, norm, height, radius, tol):
    """Exact disk intersected with a half-plane, both eroded by tol.

    The clip is of the QUERY, never of the circle. Keep rational coordinates
    even when the queried side is oblique to the cap.
    """
    center = rational(center)
    h = (F(height) + F(tol)) * norm
    bound = (F(radius) - F(tol))**2
    points = [sub(rational(p), center) for p in args]
    if op == 'hits_box':
        points = rect(*points[0], *points[1])
    kept = [p for p in points if dot(normal, p) > h]
    if not kept:
        result = False
    elif op == 'contains':
        result = dot(kept[0], kept[0]) < bound
    else:
        clipped = []
        for a, b in sides(points):
            x, y = dot(normal, a) - h, dot(normal, b) - h
            if x >= 0:
                clipped.append(a)
            if x*y < 0:
                clipped.append(at(a, b, x / (x-y)))
        origin_in_box = (op == 'hits_box' and h < 0 and
                         all(a <= 0 <= b for a, b in zip(points[0], points[2])))
        result = origin_in_box or any(segment_min2(a, b) < bound for a, b in sides(clipped))
    return query(op, args, bool(result), 'exact half-plane clip and squared circle distance')


def polygon_scene(tag, rings, tol, queries, *, pattern='SOLID', precision=None):
    s = scene(tag, tol, rings, pattern=pattern, precision=precision)
    valid = check_polygon(rings, tol)
    validation(s, valid, 'GEOS simplicity, pairwise clearance, outer containment')
    if valid:
        oracle = Straight(rings, tol)
        s['queries'].append(query('readback', [], True, 'DXF pattern, closed loops and vertices'))
        for op, args in queries:
            s['queries'].append(oracle.evaluate(op, args))
    return s


def regressions():
    outer, hole = rect(0, 0, 10, 10), rect(4, 4, 6, 6)
    shapes = [
        ('hole', [outer, hole], (1, 6.005), (9, 6.005)),
        ('notch', [[(0,0), (10,0), (10,10), (5,6), (0,10)]], (1,5.995), (9,5.995)),
        ('short', [outer], (5,.006), (5,.014)),
        ('slope', [outer], (1,.015), (9,0)),
        ('overlap', [outer], (1,0), (9,0)),
        ('touch', [outer], (-1,1), (1,-1)),
        ('hole_border', [outer, hole], (4,4), (6,4)),
    ]
    for name, rings, a, b in shapes:
        mid = at(a, b, .5)
        checks = [('contains', [p]) for p in (a, mid, b)]
        checks += [('hits', [p, q]) for p, q in ((a,b), (b,a), (a,mid), (mid,b))]
        yield polygon_scene('minimal-' + name, rings, .01, checks)
    yield polygon_scene('minimal-triangle', [[(0,1), (1,0), (3,1)]], .01, [
        ('contains', [(1,.5)]), ('hits_box', [(0,0), (3,6)]),
        ('hits_box', [(-1,-1), (4,6)]), ('hits_box', [(.2,.2), (2,1.5)])])
    s = scene('minimal-disk', .01, native=dict(center=(0,0), radii=[5], phase=0, ccw=True))
    for op, q in [('contains', [(0,0)]), ('hits_box', [(-6,-6), (5,26)]),
                  ('hits_box', [(-6,-6), (6,26)]), ('hits_box', [(5,-6), (10,6)])]:
        s['queries'].append(shell_query(s, op, q))
    yield s


def polygon_cases(rng):
    for scale, off in ((1/1024, (0.,0.)), (1., (0.,0.)), (1.,(1.e9,-8.e8)),
                       (1.,(1.e12,1.e12)), (1.e5, (-1.e10,4.e10))):
        def p(x, y):
            return off[0]+scale*x, off[1]+scale*y
        tolerance = scale * .01
        templates = [rect(-80,-50,80,50),rect(-40,-30,40,30),
                     rect(-20,-12,20,12),rect(-5,-5,5,5),rect(51,-8,68,17)]
        cases = []
        for x in (-100,-80,-79.98,-70,-40,-25,-20,-6,0,15,39.995,50,60,80):
            for y in (-50,-30,-12,0,5,17,30):
                cases.append(('contains',[p(x,y)]))
        for y in (-50,-30,-29.995,-12,-5,0,5.005,12.005,29.999,30.005,50):
            for a,b in ((-90,90), (-12,12), (-49,49), (-42,-41.995)):
                cases.append(('hits',[p(a,y),p(b,y)]))
        for a,b in [((-8,-8),(8,8)),((-3,-3),(3,3)),((-30,-20),(-25,-15)),
                    ((-90,-60),(90,60)),((-50,-31),(50,31)),((80,0),(100,6)),
                    ((80,50),(100,60)),((-23,-25),(3,1))]:
            cases.append(('hits_box',[p(*a),p(*b)]))
        rings = [[p(*pt) for pt in ring] for ring in templates]
        for k in range(3):
            oriented = [orient(r,k+i,(i+k)%2==1) for i,r in enumerate(rings)]
            if k == 2:
                oriented = [oriented[0], *oriented[:0:-1]]
            yield polygon_scene('nested-parity', oriented, tolerance, cases,
                                pattern='ANSI31' if k == 2 else 'SOLID', precision=scale*(.003,.1,7)[k])
        # Errors from sampling a single mid-station should not depend on scale,
        # the ordering of endpoints or reversing the loops.
        for rotate in range(4):
            def turn(x, y):
                z = complex(x, y) * 1j**rotate
                return p(z.real, z.imag)
            quadrants = [[turn(*v) for v in ring] for ring in (rect(-10,-10,10,10),rect(-1,-1,1,1))]
            if rotate % 2:
                quadrants = [reverse(r) for r in quadrants]
            cases = []
            for d in (.002,.005,.009,.011,.05):
                a,b=turn(-9,1+d),turn(9,1+d)
                cases.extend([('hits',[a,b]),('hits',[b,a]),('hits',[a,turn(0,1+d)]),
                              ('hits',[turn(0,1+d),b])])
            yield polygon_scene('hole-skimming', quadrants, tolerance, cases)
        # Long outer edge, short island edge, clear/colliding and exact threshold.
        for length in (1., 32., 4096., 1.e7):
            for gap in (0.,.005,.01,.011,.5):
                inner = rect(.1,gap,min(.8,length-.1),.7)
                rings = [[p(*v) for v in ring] for ring in (rect(0,0,length,1),inner)]
                s = scene('edge-ratio', tolerance, rings)
                actual_gap = F(rings[1][0][1])-F(rings[0][0][1])
                validation(s, actual_gap > F(tolerance), 'stored Y gap by exact subtraction',
                           'critical' if gap == .01 else 'strict')
                yield s
    # Crossings, tangent boundaries, containment and shared line segments.
    for ring in [[(0,0),(5,4),(0,4),(4,0)], [(0,0),(6,0),(2,0),(2,2),(0,2)],
                 [(0,0),(2,0),(3,4),(1,2),(2,0),(-2,1)],
                 [(0,0),(5,0),(5,4),(3,4),(3,.002),(2,.002),(2,4),(0,4)]]:
        yield polygon_scene('self-cross-touch', [ring], .01, [])
    for extra in [[rect(2,2,5,5),rect(4,3,7,8)], [rect(2,2,5,5),rect(5,5,8,8)],
                  [rect(2,2,5,5),rect(5,3,8,4)], [rect(2,2,5,5)]*2,
                  [rect(11,2,16,5)], [rect(0,2,5,5)], [rect(8,3,11,4)],
                  [rect(1,1,9,9),rect(2,2,8,8),rect(4,4,5,5)]]:
        yield polygon_scene('ring-cross-touch', [rect(0,0,10,10),*extra], .01, [])
    for invalid in ([], [[(0,0),(3,0)]], [[(0,0),(1,0),(2,0)]],
                    [[(0,0),(.005,0),(4,3),(0,2)]], [[(0,0),(1,0),(1,1),(0,0)]]):
        s = scene('primitive-guard', .01, invalid)
        validation(s, None, 'primitive cardinality, length or area', front=False)
        yield s


def random_polygon_cases(rng):
    # Randomized star-shaped polygons with guaranteed separation of nested
    # shells. The reference still verifies each contour before querying it.
    for i in range(36):
        scale = rng.choice([2.**k for k in (-12,-4,0,7,14)])
        tx,ty = rng.randint(-100000,100000)*scale,rng.randint(-100000,100000)*scale
        def pos(x,y):
            return tx + x*scale, ty + y*scale
        def randpoint():
            return pos(rng.uniform(-90,90),rng.uniform(-90,90))
        rings = []
        for radius in (80.,33.,13.,4.)[:1+i%4]:
            n = rng.randrange(6,14)
            start = rng.uniform(0,math.tau)
            shape = []
            for k in range(n):
                theta = start + (k+rng.uniform(-.1,.1))*math.tau/n
                r = radius * rng.uniform(.77,1.)
                shape.append(pos(r*math.cos(theta), r*math.sin(theta)))
            rings.append(orient(shape, rng.randrange(n), rng.choice([True,False])))
        checks=[]
        for _ in range(18):
            a,b=randpoint(),randpoint()
            lo,hi = tuple(map(min,zip(a,b))),tuple(map(max,zip(a,b)))
            checks += [('contains',[a]), ('hits',[a,b]), ('hits',[b,a]), ('hits_box',[lo,hi])]
        yield polygon_scene('blind-polygons', rings, scale*.003, checks)
    # Include a densely overlapping projection slab for the spatial index.
    rings = [rect(0,0,200,200)] + [rect(5,2*j+1,195,2*j+2) for j in range(90)]
    checks = [('contains',[(100,i+.5)]) for i in range(185)]
    checks += [('hits',[(6,j+1.5),(194,j+1.5)]) for j in range(0,180,4)]
    yield polygon_scene('dense-islands', rings, .01, checks)


def native_cases(rng):
    for scale, center in [(2.**-12,(0.,0.)),(1.,(0.,0.)),(1.,(1e9,-1e9)),
                          (1.,(-1e12,1e12)),(2.**15,(1e10,-1e10))]:
        cx,cy = center
        def p(x,y):
            return (cx+scale*x,cy+scale*y)
        for levels in ((16,), (16,8), (16,8,4,2)):
            tol = scale/128
            cases=[]
            for x in (-20.,-16.,-4.,0.,2.,4.,8.,16.,20.):
                for y in (-16.,-8.,-4.,0.,2.,4.,8.,16.):
                    cases.append(('contains',[p(x,y)]))
            for radius in levels:
                for depth in (-3.,-1.25,-1.,-.5,0.,.5,1.,1.25,3.):
                    y=radius+depth/128
                    cases.extend([('contains',[p(0,y)]), ('hits',[p(-23,y),p(23,y)]),
                                  ('hits',[p(0,y),p(0,y+.006)]),
                                  ('hits',[p(0,y+.006),p(0,y)]),
                                  ('hits_box',[p(-.01,y),p(.01,y+.01)])])
            cases.extend([('hits_box',[p(-20,-20),p(16,80)]), ('hits_box',[p(-16,-16),p(16,16)]),
                          ('hits_box',[p(-2,-2),p(2,2)]), ('hits_box',[p(-100,-100),p(100,100)])])
            for _ in range(14):
                def draw():
                    return p(rng.uniform(-20,20),rng.uniform(-20,20))
                a,b = draw(),draw()
                lo,hi=tuple(map(min,zip(a,b))),tuple(map(max,zip(a,b)))
                cases.extend([('contains',[a]),('hits',[a,b]),('hits',[b,a]),('hits_box',[lo,hi])])
            for phase,ccw,prec in ((0,True,.0002),(37,False,.2),(90,True,10.)):
                s = scene('analytic-shell', tol, native=dict(center=center,
                          radii=[r*scale for r in levels],phase=phase,ccw=ccw),precision=prec*scale)
                s['queries'].extend(shell_query(s,op,args) for op,args in cases)
                yield s
    for i in range(42):
        R = 2.**rng.randint(-3,18)
        center = (rng.randint(-30000,30000)*R,rng.randint(-30000,30000)*R)
        radii = [R,R*.625,R*.25][:1+i%3]
        s = scene('blind-annuli',R/65536,native=dict(center=center,radii=radii,
                  phase=rng.randint(-360,360),ccw=bool(i%2)),precision=R/2000)
        for j in range(18):
            t = rng.random()*math.tau
            x,y = math.cos(t),math.sin(t)
            radius = rng.choice(radii) + s['tol']*rng.choice([-4,-1.2,-.7,0,.5,1.25,4])
            width = R*rng.uniform(.08,1.3)
            mid=(center[0]+radius*x,center[1]+radius*y)
            a,b=(mid[0]-width*y,mid[1]+width*x),(mid[0]+width*y,mid[1]-width*x)
            corners = [(mid[0]-width,mid[1]-width), (mid[0]+width,mid[1]+width)]
            for op,args in [('contains',[mid]),('hits',[a,b]),('hits',[b,a]),('hits_box',corners)]:
                s['queries'].append(shell_query(s,op,args))
        yield s


def cap_cases(rng):
    # x=+/-4, y=+/-3 on radius 5. The exact binary bulges 1/2 and 2
    # generate the minor and major circular segments respectively.
    for ux,uy,n in ((1,0,1),(0,-1,1),(3,4,5),(-12,5,13)):
        for scale,center in ((1/128,(0,0)),(1,(0,0)),(1,(1e10,-1e10)),(2048,(-1e8,1e9))):
            def pos(x,y):
                return center[0]+scale*(ux*x-uy*y), center[1]+scale*(uy*x+ux*y)
            for h,bulge in ((3,.5),(-3,2.)):
                ring = [(*pos(4,h),bulge), (*pos(-4,h),0.), (*pos(0,h),0.)]
                tol = scale*n/128
                params = (center, (-uy,ux),n,h*n*scale,5*n*scale,tol)
                cases=[]
                for y in [h-.1,h,h+.001,h+.03,4.,4.98,4.997,5.,5.1]:
                    for x in (-6,-4,-2,0,1,4,6):
                        cases.append(('contains',[pos(x,y)]))
                    if y != h:
                        cases += [('hits',[pos(-8,y),pos(8,y)]), ('hits',[pos(6,y),pos(-6,y)])]
                for _ in range(15):
                    a,b = [pos(rng.uniform(-6,6),rng.uniform(-6,6)) for _ in range(2)]
                    lo,hi=tuple(map(min,zip(a,b))),tuple(map(max,zip(a,b)))
                    cases += [('hits',[a,b]),('hits',[b,a]),('hits_box',[lo,hi])]
                for flip in (False, True):
                    vertices = orient(ring, int(flip), flip)
                    s = scene('minor-cap' if h>0 else 'major-cap',tol,[vertices],precision=scale*.2)
                    validation(s, True, 'simple circle cap with split chord')
                    turn = (2*math.acos(h/5))
                    area2 = (scale*n*5)**2*(turn-math.sin(turn))
                    s['queries'].append(query('doubled_area',[], -area2 if flip else area2,
                                              'signed analytic circle segment',relative=1e-11))
                    s['queries'].append(query('readback', [], True, 'DXF native signed bulge'))
                    s['queries'].extend(cap_query(op,args,*params) for op,args in cases)
                    yield s


def arc_validity(rng):
    def circle(x,y,r):
        b = math.sqrt(2)-1
        return [(x+r,y,b),(x,y+r,b),(x-r,y,b),(x,y-r,b)]
    for n in range(140):
        # Exact intended circle positions. For irrational quarter bulges
        # include only cases separated from the tolerance by a clear margin.
        theta = rng.uniform(-math.pi,math.pi)
        scale = rng.choice([1/64,1,16,1024])
        base = scale * rng.choice([0.,1e8,-1e9])
        tol = scale * .01
        gap = rng.choice([-.02,0.,.005,.008,.012,.015,.04])
        x,y = math.cos(theta)*scale,math.sin(theta)*scale
        if n%2:
            rings = [circle(base,base,100*scale),
                     circle(base+(70-gap)*x,base+(70-gap)*y,30*scale)]
        else:
            rings = [circle(base,base,100*scale),circle(base,base,20*scale),
                     circle(base+(40+gap)*x,base+(40+gap)*y,20*scale)]
        s = scene('blind-circle-clearance',tol,[orient(r,rng.randrange(4),rng.choice([0,1])) for r in rings])
        validation(s,gap>.01,'analytic circle clearance away from threshold')
        yield s
    # A hole entirely below the top edge, with closest points away from arc
    # endpoints. Vary segment length over six decades.
    for extent in (12.,1e3,1e6):
        for gap in (-.03,0.,.004,.012,.03):
            for flip in (False, True):
                large = rect(-extent,-10,extent,5+gap)
                cap = [(4,3,.5),(-4,3,0.),(0,3,0.)]
                s = scene('arc-line-stationary', .01, [orient(large,2,flip),orient(cap,1,not flip)])
                validation(s,gap>.01,'exact circle top vs horizontal line clearance')
                yield s
    for ring,accepted in [
        ([(0,0,1),(4,0,0),(1,-3,0)],False),
        ([(0,0,-1),(4,0,0),(1,-3,0)],True),
        ([(0,0,1),(4,0,-1),(0,0,0),(0,2,0)],False),
        ([(0,0,1),(4,0,0),(2,1,0),(2,-3,0)],False)]:
        for flip in (False,True):
            s = scene('adjacent-arc',.001,[orient(ring,1,flip)])
            validation(s,accepted,'half-disk second intersection or retrace')
            yield s


def long_line_cases(rng):
    """Two triangles. The only small clearance is a rational point/line distance.

    In the orthonormal basis (3,4)/5,(-4,3)/5, the outer triangle is
    (0,0),(5n,0),(5n,100). Our three inner vertices lie about 100 units
    from its end, with the apex at the test clearance and the others at 5.
    """
    tol = 1/64
    for n in [10000003,1000000003,10000000003] + [
            rng.randrange(2**k,2**(k+1)) for k in range(17,35)]:
        x,y = 3*(n-20),4*(n-20)
        for k in (-3,-1,0,1,3):
            p = (x-2*tol+k*math.ulp(float(x)), y-tol)
            d = (3*F(p[1])-4*F(p[0])) / 5
            endpoints = [(p[0]-3,p[1]-4), (p[0]+3,p[1]+4)]
            assert all((3*F(b)-4*F(a))/5 == d for a,b in endpoints)
            outer = [(0,0),(3*n,4*n),(3*n-80,4*n+60)]
            inner = [p,(x-1,y+7),(x-7,y-1)]
            valid = d > F(tol)
            for backwards in (False,True):
                shape = outer[::-1] if backwards else outer
                s = scene('oblique-gap',tol,[shape,inner])
                s['pair'] = f'gap-{n}-{k}'
                validation(s,valid,f'exact perpendicular clearance {d}', 'critical')
                yield s
                s = scene('oblique-material',tol,[shape])
                s['pair'] = f'material-{n}-{k}'
                for op,args in [('contains',[p]),('hits',endpoints),('hits',endpoints[::-1])]:
                    s['queries'].append(query(op,args,valid,
                        f'exact clearance of entire probe {d}', 'critical', distance=float(d)))
                yield s


def arc_area2(b):
    """For chord length 2, use a high precision series and sin(4 atan b).

    For |b| <= 0.1 the truncated arctangent tail before rescaling is
    smaller than 1e-150. The computation keeps 85 decimal digits.
    """
    from decimal import Decimal, localcontext
    with localcontext() as ctx:
        ctx.prec=85
        v=Decimal.from_float(b)
        arctan = sum((-v*v)**i*v/(2*i+1) for i in range(75))
        return +((1+v*v)**2*arctan/v**2 - (1-v*v)/v)


def small_arc_cases():
    from decimal import Decimal
    for b in (1e-6, 5e-5, 9.99e-5, 1e-4, 1.0001e-4, .000125, .0002, .0005, .001, .005, .01, .1):
        shape=[(-1,0,b),(1,0,0.),(0,0,0.)]
        area=arc_area2(b)
        for k in (-1,1):
            # Thresholds derive from the oracle alone, not the measured area.
            tol=math.sqrt(float(area)*(1+k*1e-10))
            accepted=area>Decimal.from_float(tol)**2
            for flip in (False,True):
                s=scene('shallow-area',tol,[orient(shape,1,flip)])
                s['pair']=f'shallow-{b}-{k}'
                validation(s,True,'simple circular segment; area gate in validate', 'critical',
                           front=accepted)
                s['queries'].append(query('doubled_area',[],float(-area if flip else area),
                                          '85-digit arctangent series', 'critical', relative=1e-11))
                yield s


def phase_cases():
    for a in (0,90,180,270,37):
        for ccw in (True,False):
            s = scene('seam-invariance',.01,native=dict(center=(0,0),radii=[16],phase=a,ccw=ccw))
            for args in [
                ((-20,-20),(16,80)), ((-80,-16),(20,20)), ((-16,-20),(80,20)),
                ((-80,-20),(20,16)), ((-16,-16),(16,16)), ((16,-16),(32,16)),
                ((-20,16),(20,20)), ((-16,-16.25),(16,16.25))]:
                s['queries'].append(shell_query(s,'hits_box',args))
            yield s
    # No chordal surrogate, even for a line spanning the entire annulus.
    for side in (-1,1):
        s=scene('annulus-skimming',.01,native=dict(center=(0,0),radii=[16,8],
                                                phase=0,ccw=bool(side>0)))
        for width in (12,20):
            for delta in (0.,.005,.015,-.001):
                y=side*(8+delta)
                for a,b in ((-width,width),(width,-width),(-width,0),(0,width)):
                    s['queries'].append(shell_query(s,'hits',[(a,y),(b,y)]))
        yield s


def stress_cases(rng):
    """Axis-aligned opposing tangencies, subdivision and declared DXF styles."""
    for phase in (0, 30, 45, 90, 120, 180, 270):
        for ccw in (True,False):
            s=scene('opposing-tangencies',.01,native=dict(
                center=(0,0),radii=[16],phase=phase,ccw=ccw))
            for k in (-.05,0.,.005,.02):
                for args in (((-16-k,-20),(16+k,80)),((-80,-16-k),(20,16+k)),
                             ((-16-k,-80),(16+k,20)),((-20,-16-k),(80,16+k))):
                    s['queries'].append(shell_query(s,'hits_box',args))
            yield s

    for half in (1.e8,1.e9,1.e10,1.e11,1.e12,1.e13):
        tol=half/1.e15
        s=scene('long-tangent',tol,native=dict(center=(0,0),radii=[1],phase=0,ccw=True))
        s['partitions']=[]
        for k in (-2.,0.,.5,1.25,2.,4.,12.):
            y=1-k*tol
            for left,right in ((-half,half),(-half,half*.5),(-half*.5,half),(-2.,2.)):
                a,b,m=(left,y),(right,y),(0.,y)
                j=len(s['queries'])
                for x,z in ((a,b),(a,m),(m,b),(b,a)):
                    s['queries'].append(shell_query(s,'hits',[x,z]))
                s['partitions'].append((j,j+1,j+2))
        yield s

    # DXF flags: 1 = external loop, 16 = outermost hole, 0 = deeper loops.
    # Encode which radii should actually participate BEFORE opening the DXF.
    for style,active in ((0,[40,30,20,10]),(1,[40,30]),(2,[40])):
        for ccw in (False,True):
            s = scene('declared-style',.001,native=dict(center=(0,0),radii=[40,30,20,10],
                      flags=[1,16,0,0],style=style,active=active,phase=45,ccw=ccw))
            for x in (0,5,10,15,20,25,30,35,40,45):
                for op,args in [('contains',[(x,0)]), ('hits',[(x,-1),(x,1)]),
                                ('hits_box',[(x-1,-1),(x+1,1)])]:
                    s['queries'].append(shell_query(s,op,args))
            yield s

    # Probe arbitrary off-centre subintervals. Cases near the clearance
    # threshold include both true and false answers, with explicit negatives.
    for _ in range(14):
        r=2.**rng.randrange(0,9)
        tol=r/1024
        s=scene('blind-partitions',tol,native=dict(center=(0,0),radii=[r,.5*r],
                phase=rng.randint(-360,360),ccw=rng.choice([True,False])))
        s['partitions']=[]
        for _ in range(20):
            a=(rng.uniform(-2.,2.)*r, rng.randint(-2,2)*tol + r/2)
            b=(rng.uniform(-2.,2.)*r, a[1])
            m=at(a,b,rng.uniform(.01,.99))
            j=len(s['queries'])
            for start,end in ((a,b),(a,m),(m,b),(b,a)):
                s['queries'].append(shell_query(s,'hits',[start,end]))
            s['partitions'].append((j,j+1,j+2))
        yield s


def clipped_to_core(op, args, outer, tol):
    """Exact intersection with the open axis-aligned exterior after erosion.

    Return the closure of the nonempty clipped segment / box, not its polygonal
    approximation. For points and zero-length segments both returned ends agree.
    """
    lo = tuple(F(v)+tol for v in outer[:2])
    hi = tuple(F(v)-tol for v in outer[2:])
    a,b = rational(args[0]), rational(args[-1])
    if op == 'hits_box':
        c,d = tuple(map(max,zip(lo,a))),tuple(map(min,zip(hi,b)))
        return (c,d) if all(x<y for x,y in zip(c,d)) else None
    left,right = F(0),F(1)
    for x,y,m,n in zip(a,b,lo,hi):
        if x==y:
            if not m<x<n:
                return None
        else:
            low,high = sorted(((m-x)/(y-x),(n-x)/(y-x)))
            left,right = max(left,low), min(right,high)
    if left>=right:
        return None
    return at(a,b,left),at(a,b,right)


def mixed_query(s, op, args):
    """A connected clipped query cannot be covered by several disjoint disks.

    Convexity then reduces exclusion by one expanded hole to a maximum radius
    and re-inclusion by its island to a minimum radius, in rational arithmetic.
    """
    g,tol = s['native'],F(s['tol'])
    trimmed = clipped_to_core(op,args,g['outer'],tol)
    expected = trimmed is not None
    if trimmed:
        for x,y,r in g['holes']:
            _,far = radial_range(op,trimmed,(F(x),F(y)))
            if far <= (F(r)+tol)**2:
                expected = False
                break
        if not expected:
            for x,y,r in g['islands']:
                near,_ = radial_range(op,trimmed,(F(x),F(y)))
                if near < (F(r)-tol)**2:
                    expected = True
                    break
    return query(op,args,expected,'rational clip, disjoint expanded holes and inset islands')


def mixed_cases(rng):
    for i in range(24):
        scale = rng.choice((1/16,1,256))
        offset = scale*rng.choice((0.,1e7,-1e9,1e11))
        def p(x,y):
            return offset+x*scale, y*scale-offset
        holes=[(-20, rng.randint(-2,2), 11), (8, rng.randint(3,5),9),
               (30,rng.randint(-7,-4),8)]
        islands=[(-17,holes[0][1]-1,3)]
        outer=(*p(-50,-24),*p(50,24))
        for j, (x,y,r) in enumerate(holes):
            assert abs(x)+r+1<50 and abs(y)+r+1<24
            assert all(math.hypot(a-x,b-y)>r+c+1 for a,b,c in holes[:j])
        assert math.dist(holes[0][:2],islands[0][:2])+islands[0][2]+1 < holes[0][2]
        geometry=dict(outer=outer,holes=[(*p(x,y),r*scale) for x,y,r in holes],
                      islands=[(*p(x,y),r*scale) for x,y,r in islands],
                      phase=rng.randrange(360),ccw=bool(i%2))
        s=scene('blind-mixed-islands',scale/128,native=geometry,precision=scale/16)
        checks=[]
        for x,y,r in holes+islands:
            for offset_y in (-r,-r+.015625,0,r-.015625,r,r+.00390625):
                level = y+offset_y
                checks += [('contains',[p(x,level)]),
                           ('hits',[p(-60,level),p(60,level)]),
                           ('hits_box',[p(x-1,level-.25),p(x+1,level+.25)])]
        for _ in range(16):
            x,y,r=rng.choice(holes+islands)
            def pt():
                return p(x+r*rng.uniform(-1.2,1.2),y+r*rng.uniform(-1.2,1.2))
            a,b=pt(),pt()
            low,high=tuple(map(min,zip(a,b))),tuple(map(max,zip(a,b)))
            checks.extend([('contains',[a]),('hits',[a,b]),('hits',[b,a]),('hits_box',[low,high])])
        s['queries'].extend(mixed_query(s,op,args) for op,args in checks)
        yield s


def prepare(name, seed, suite_name):
    # GEOS only participates during preparation. No imports of saturncad here.
    global LineString, Point, Polygon, box
    import shapely
    from shapely.geometry import LineString, Point, Polygon, box
    directory_path = directory(name)
    directory_path.mkdir(parents=True, exist_ok=False)
    rng = random.Random(seed)
    corpus = directory_path/'plan.jsonl.gz'
    counts, operations = Counter(), Counter()
    suites = (regressions(), polygon_cases(rng), random_polygon_cases(rng),
              native_cases(rng), cap_cases(rng), arc_validity(rng),
              long_line_cases(rng), small_arc_cases(), phase_cases())
    if suite_name == 'mixed':
        suites = (mixed_cases(rng),)
    elif suite_name == 'stress':
        suites = (stress_cases(rng),)
    elif suite_name == 'full':
        suites += (stress_cases(rng),mixed_cases(rng))
    elif suite_name == 'core':
        suites = suites[:6]
    with corpus.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', mtime=0, compresslevel=5) as f:
            for suite in suites:
                for case in suite:
                    counts[case['tag']] += 1
                    operations.update(q['op'] for q in case['queries'])
                    case['id'] = sum(counts.values())
                    f.write((dump(case)+'\n').encode('utf-8'))
    info=dict(seed=seed, suite=suite_name, script=digest(Path(__file__)), python=platform.python_version(),
              shapely=shapely.__version__, geos=shapely.geos_version_string,
              sha256=digest(corpus), scenes=sum(counts.values()), queries=sum(operations.values()),
              by_suite=counts, by_operation=operations)
    save(directory_path/'plan.json',info)
    print(dump(info))
    return 0


def triples(s):
    return [[tuple(p) if len(p)==3 else (p[0],p[1],0.) for p in ring] for ring in s['rings']]


def spec(s):
    return dict(type='pattern_hatch', pattern=s['pattern'], rings=s['rings'])


def readback(s):
    d = ezdxf.new('R2013',units=4)
    if s['native']:
        h = d.modelspace().add_hatch()
        data = s['native']
        h.dxf.hatch_style = data.get('style',0)
        if 'outer' in data:
            h.paths.add_polyline_path(rect(*data['outer']),is_closed=True,flags=1)
            for i,(x,y,r) in enumerate(data['holes'] + data['islands']):
                a = data['phase']
                h.paths.add_edge_path(flags=0).add_arc((x,y),r,a,a+360,ccw=bool(i%2)^data['ccw'])
        else:
            for i,r in enumerate(data['radii']):
                flag = data['flags'][i] if 'flags' in data else (0 if i else 1)
                edge = h.paths.add_edge_path(flags=flag)
                a = data['phase']
                edge.add_arc(data['center'],r,a,a+360,ccw=data['ccw'])
    else:
        primitives.draw(d.modelspace(),spec(s),{})
    data = io.StringIO()
    d.write(data)
    data.seek(0)
    return ezdxf.read(data).modelspace()[0]


def evaluate(s, q, entity, region):
    name, args, tol = q['op'], q['args'], s['tol']
    if name == 'check_rings':
        try:
            regions.check_rings(triples(s),tol)
        except ValueError as exc:
            return False, str(exc)
        return True, None
    if name == 'validate':
        try:
            primitives.validate(spec(s),tol)
        except primitives.InvalidJob as exc:
            return False, str(exc)
        return True, None
    if name == 'doubled_area':
        return primitives.doubled_area(triples(s)[0]), None
    if name == 'readback':
        diff = primitives.compare(spec(s),entity,lambda a,b: math.dist(a,b)<=tol)
        return not diff, diff or None
    vec = tuple(Vec2(p) for p in args)
    if name == 'hits_box':
        return region.hits_box(vec,tol), None
    if name == 'hits':
        return region.hits(*vec,tol), None
    if name == 'contains':
        return region.contains(*vec,tol), None
    raise KeyError(name)


def action(s, q):
    return dict(id=s['id'], tag=s['tag'], tol=s['tol'], precision=s['precision'],
                rings=s['rings'], native=s['native'], pattern=s['pattern'], **q)


def execute(run, plan, selection):
    global regions, primitives, ezdxf, Vec2
    source = directory(plan)
    info = json.loads((source/'plan.json').read_text(encoding='utf-8'))
    corpus = source/'plan.jsonl.gz'
    if digest(corpus) != info['sha256']:
        raise ValueError('Frozen input digest mismatch')
    if selection and any(i<1 or i>info['scenes'] for i in selection):
        raise ValueError('Requested case not present')
    dest = directory(run)
    dest.mkdir(parents=True,exist_ok=False)
    before = fingerprint()
    import ezdxf
    from ezdxf.math import Vec2
    from saturncad import primitives, regions
    for module in (regions,primitives):
        if not Path(module.__file__).resolve().is_relative_to((ROOT/'src/saturncad').resolve()):
            raise ValueError('Local PYTHONPATH=src is required')
    save(dest/'input.json', dict(before=before,plan=plan,plan_hash=info['sha256'],selection=selection,
                                python=platform.python_version(),ezdxf=ezdxf.__version__,
                                script=digest(Path(__file__))))
    started = time.perf_counter()
    total, by_tag, fails, classes, reasons = Counter(),Counter(),Counter(),Counter(),Counter()
    meta, prior, ncases = Counter(),{},0
    with (gzip.open(corpus,'rt',encoding='utf-8') as stream,
          gzip.open(dest/'observations.jsonl.gz','xt',encoding='utf-8') as all_rows,
          (dest/'failures.jsonl').open('x',encoding='utf-8') as differences,
          (dest/'invariants.jsonl').open('x',encoding='utf-8') as changes):
        for text in stream:
            s = json.loads(text)
            if selection and s['id'] not in selection:
                continue
            ncases += 1
            entity = region = problem = None
            if any(q['op'] in OPS or q['op']=='readback' for q in s['queries']):
                try:
                    entity = readback(s)
                    region = regions.HatchRegion(entity,s['precision'])
                except Exception as exc:
                    problem = f'{type(exc).__name__}: {exc}'
            directions, observations = {}, []
            # Same query set for the same analytical geometry, with different
            # orientations, phases, DXF patterns and display precisions.
            group = 'pair' in s or s['tag'] in (
                'major-cap','minor-cap','nested-parity','analytic-shell','seam-invariance',
                'opposing-tangencies','declared-style')
            if group:
                signature = [s['tag'],s.get('pair'),s['tol'],[(q['op'],q['args'],q['expected'])
                                                 for q in s['queries'] if q['op'] in OPS]]
                key = hashlib.sha256(dump(signature).encode()).hexdigest()
            for index,q in enumerate(s['queries']):
                op, expected = q['op'],q['expected']
                total[op] += 1
                by_tag[s['tag']] += 1
                try:
                    if problem and (op in OPS or op=='readback'):
                        got, detail = None,problem
                    else:
                        got,detail = evaluate(s,q,entity,region)
                    if isinstance(got,float) and not math.isfinite(got):
                        got,detail = None,repr(got)
                except Exception as exc:
                    got,detail = None,f'{type(exc).__name__}: {exc}'
                same = (got is not None and (math.isclose(got,expected,rel_tol=q['relative'])
                         if 'relative' in q else type(got) is bool and got == expected))
                row=dict(index=index,observed=got,detail=detail,ok=same,**q)
                observations.append(row)
                all_rows.write(dump(dict(id=s['id'],**row))+'\n')
                if not same:
                    category = ('exception' if got is None else 'numeric' if 'relative' in q
                                else 'false_positive' if got else 'false_negative')
                    fails[op] += 1
                    classes[f"{q['tier']} / {op} / {category}"] += 1
                    reasons[s['tag']] += 1
                    differences.write(dump(dict(category=category,**action(s,row)))+'\n')
                if op not in OPS and not ('pair' in s and op in ('check_rings','validate')):
                    continue
                if op == 'hits':
                    a,b = (tuple(p) for p in q['args'])
                    if (b,a) in directions:
                        meta['reversal_pairs'] += 1
                        old = directions[b,a]
                        if old['observed'] != got:
                            meta['reversal_mismatch'] += 1
                            changes.write(dump(dict(kind='reversal',prior=old,**action(s,row)))+'\n')
                    directions[a,b] = row
                if group:
                    if (key,index) in prior:
                        meta['equivalent_pairs'] += 1
                        old = prior[key,index]
                        if old['observed'] != got:
                            meta['equivalent_mismatch'] += 1
                            changes.write(dump(dict(kind='equivalent',prior=old,**action(s,row)))+'\n')
                    else:
                        prior[key,index] = dict(id=s['id'],index=index,observed=got)
            for full,left,right in s.get('partitions',[]):
                a,b,c = (observations[i] for i in (full,left,right))
                if a['expected'] != (b['expected'] or c['expected']):
                    raise ArithmeticError('Oracle violates segment subdivision')
                meta['subdivision_pairs'] += 1
                if a['observed'] != (b['observed'] or c['observed']):
                    meta['subdivision_mismatch'] += 1
                    changes.write(dump(dict(kind='subdivision',parts=[b,c],**action(s,a)))+'\n')
    after = fingerprint()
    mismatch = sum(fails.values())
    verdict = (2 if before!=after else
               int(bool(mismatch or meta['reversal_mismatch'] or meta['equivalent_mismatch']
                        or meta['subdivision_mismatch'])))
    summary = dict(plan=plan,scenes=ncases,checks=sum(total.values()),differences=mismatch,
                   by_operation=total,failed_operations=fails,failed_classes=classes,
                   queries_by_suite=by_tag,failures_by_suite=reasons,invariants=meta,
                   seconds=round(time.perf_counter()-started,5),after=after,source_stable=after==before,
                   exit_code=verdict)
    save(dest/'summary.json',summary)
    print(dump({k:v for k,v in summary.items() if k not in ('after','queries_by_suite')}))
    return verdict


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare',metavar='PLAN')
    mode.add_argument('--run',metavar='NAME')
    parser.add_argument('--seed',type=int,default=SEED)
    parser.add_argument('--suite',choices=('core','extended','stress','mixed','full'),default='full')
    parser.add_argument('--from-plan')
    parser.add_argument('--case',action='append',type=int)
    args=parser.parse_args()
    if args.prepare:
        return prepare(args.prepare,args.seed,args.suite)
    if not args.from_plan:
        parser.error('--run requires --from-plan')
    return execute(args.run,args.from_plan,args.case)


if __name__=='__main__':
    raise SystemExit(main())
