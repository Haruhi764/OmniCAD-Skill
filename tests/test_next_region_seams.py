"""填充区域定向回归，所有输入由内存生成并经 DXF 写回重开。

接缝用圆盘与半平面判真，孔洞用内含关系判真，远端直线以输入浮点数的
精确有理值对照。覆盖正反查询、分弧、反向环与忽略内环的填充样式。
"""
from fractions import Fraction
import io
import math
import random
import unittest

import ezdxf
from ezdxf.math import Vec2

from saturncad.regions import HatchRegion


TOL = .01


def hatch():
    return ezdxf.new(units=4).modelspace().add_hatch()


def reopen(h):
    stream = io.StringIO()
    h.doc.write(stream)
    stream.seek(0)
    return HatchRegion(ezdxf.read(stream).modelspace()[0], TOL)


def rectangle(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def cap(*, cw=False, hole=False, split=False, gap=0.):
    h = hatch()
    if hole:
        h.paths.add_polyline_path(rectangle(-50, -50, 50, 50), flags=1)
    path = h.paths.add_edge_path(flags=int(not hole))
    # Radius 5 disk cut by 2x - y <= 10. DXF stores the angle and the
    # adjoining integer endpoint separately, even for an exact 3-4-5 join.
    arc = [(0., 306.86989764584405)]
    if split:
        arc = [(0., 180.), (180., 306.86989764584405)]
    if cw:
        path.add_line((5, 0), (3, -4+gap))
        arc.reverse()
    for start, end in arc:
        path.add_arc((0, 0), 5, start, end, ccw=not cw)
    if not cw:
        path.add_line((3, -4+gap), (5, 0))
    return reopen(h)


def disk(phase=0., split=False, offset=(0., 0.)):
    h = hatch()
    path = h.paths.add_edge_path(flags=1)
    step = 180 if split else 360
    for start in range(0, 360, step):
        path.add_arc(offset, 5, phase+start, phase+start+step)
    return reopen(h)


def disk_truth(a, b, center=(0., 0.), tol=TOL):
    """Squared minimum distance on the finite segment using exact input bits."""
    x, y = (Fraction(v)-Fraction(c) for v, c in zip(a, center))
    u, v = (Fraction(w)-Fraction(c) for w, c in zip(b, center))
    dx, dy = u-x, v-y
    size = dx*dx+dy*dy
    dot = -x*dx-y*dy
    if dot <= 0:
        d2 = x*x+y*y
    elif dot >= size:
        d2 = u*u+v*v
    else:
        d2 = (x*v-y*u)**2/size
    return tol < 5 and d2 < (5-Fraction(tol))**2


class MaterialPrecision(unittest.TestCase):
    def both(self, region, a, b, expected, tol=TOL):
        self.assertEqual((region.hits(a, b, tol), region.hits(b, a, tol)),
                         (expected, expected), (a, b, tol))

    def test_native_join_ray_and_hole_polarity(self):
        for cw in (False, True):
            for hole in (False, True):
                region = cap(cw=cw, hole=hole)
                for y in (-4., math.nextafter(-4., 0.), -4.1, -3.9):
                    self.assertEqual(region.contains((-1, y), TOL), not hole)
                    self.assertEqual(region.contains((-25, y), TOL), hole)
                    self.both(region, (-1, y), (1, y), not hole)
                    self.both(region, (-30, y), (-20, y), hole)
                self.assertEqual(region.hits_box((Vec2(-30, -4), Vec2(-20, -3)), TOL), hole)
                self.assertFalse(region.contains((3, -4), TOL))
                self.assertTrue(region.on_edge((3, -4), TOL))

    def test_arc_to_arc_join_with_distinct_angle_encodings(self):
        h = hatch()
        path = h.paths.add_edge_path(flags=1)
        path.add_arc((0, 0), 5, 0, 306.86989764584405)
        path.add_arc((0, 0), 5, 306.869897645844, 360)
        r = reopen(h)
        self.assertTrue(r.contains((0, -4), TOL))
        self.assertFalse(r.contains((-8, -4), TOL))

    def test_drawing_tolerance_does_not_close_a_real_gap(self):
        with self.assertRaisesRegex(ValueError, 'not closed'):
            cap(gap=.0001)

    def test_oblique_crossing_and_near_tangent(self):
        for cw in (False, True):
            for split in (False, True):
                r = cap(cw=cw, split=split)
                self.both(r, (-5, -3), (15, -8), True)
                self.both(r, (-4000002.98, 2979996), (1.02, -6.98), True)
                self.both(r, (-7.02, -.98), (.98, -7.02), False)
                self.both(r, (-21, -7), (-19, -1), False)
                # Foot (x,-4) is well inside the chord half-plane.
                for x in (-1, -2, -2.98, -2.99, -3, -3.02):
                    for left, right in ((1, 1), (10, 6), (1000, 2), (1000000, 4)):
                        a = x-4*left, -4-x*left
                        b = x+4*right, -4+x*right
                        self.both(r, a, b, disk_truth(a, b))

    def test_off_center_hole_even_when_no_side_intersects(self):
        box = Vec2(10, 10), Vec2(90, 90)
        for theta in (0, math.radians(27)):
            c, s = math.cos(theta), math.sin(theta)
            hole = [(25+c*x-s*y, 25+s*x+c*y) for x, y in rectangle(-5, -.5, 5, .5)]
            for path in (hole, hole[::-1]):
                h = hatch()
                h.paths.add_polyline_path(rectangle(0, 0, 100, 100), flags=1)
                h.paths.add_polyline_path(path, flags=0)
                r = reopen(h)
                self.assertFalse(r.encloses_box(box, TOL))
                self.assertTrue(r.hits_box(box, TOL))
                self.assertTrue(r.encloses_box((Vec2(40, 40), Vec2(100, 100)), TOL))

    def test_circular_void_nested_island_and_disabled_paths(self):
        h = hatch()
        h.paths.add_polyline_path(rectangle(0, 0, 100, 100), flags=1)
        for radius in (8, 3):
            h.paths.add_edge_path(flags=0).add_arc((25, 25), radius, 33, 393)
        r = reopen(h)
        box = Vec2(10, 10), Vec2(90, 90)
        self.assertFalse(r.encloses_box(box, TOL))
        self.assertTrue(r.encloses_box((Vec2(24, 24), Vec2(26, 26)), TOL))
        self.assertTrue(r.encloses_box((Vec2(33, 23), Vec2(40, 27)), TOL))
        h.dxf.hatch_style = 2
        self.assertTrue(reopen(h).encloses_box(box, TOL))

    def test_remote_contacts_preserve_both_sides_of_threshold(self):
        for r in (disk(), disk(137, True), cap(split=True)):
            for a, b in [
                ((-84145277569.53603, 54033066382.96348),
                 (28048425860.107014, -18011022122.056015)),
                ((513310339894.8673, -858203061610.1388),
                 (-171103446637.33234, 286067687199.9644)),
            ]:
                # Both near-contact points are on the material side of the chord.
                self.both(r, a, b, disk_truth(a, b))

    def test_oblique_exact_tie_after_large_translation(self):
        # -15*x+8*y=17*(5-.25) gives a representable line tangent to
        # the strict radial limit. Its foot cannot be stored exactly.
        for center in ((0, 0), (1e6, -1e6), (1e9, 1e9)):
            for split in (False, True):
                r = disk(37, split=split, offset=center)
                for k in (10, 10**5, 10**10):
                    for shift in (-1/1024, 0, 1/1024):
                        x, y = center[0], center[1]+10.09375+shift
                        a, b = (x-8*k, y-15*k), (x+8*k, y+15*k)
                        self.assertEqual(disk_truth(a, b, center, .25), shift < 0)
                        self.both(r, a, b, shift < 0, .25)

    def test_translated_exact_contact_sweep(self):
        # Integer congruence on the 1/64 grid gives an exact tangent to
        # radius 5-tol, even after translating the binary input coordinates.
        for phase in (0, 37):
            for center in ((0, 0), (1e6, -1e6), (1e9, 1e9)):
                for split in (False, True):
                    r = disk(phase, split=split, offset=center)
                    for dx, dy, n in ((3, 4, 5), (5, 12, 13), (7, 24, 25), (8, 15, 17)):
                        for tol in (.125, .25, 1/64):
                            k = int(n*(5-tol)*64)
                            u = next(i for i in range(dx) if (k+dy*i) % dx == 0)
                            v = (k+dy*u)//dx
                            x, y = center[0]+u/64, center[1]+v/64
                            for length in (10, 10**5, 10**10):
                                a = x-length*dx, y-length*dy
                                b = x+length*dx, y+length*dy
                                self.assertFalse(disk_truth(a, b, center, tol))
                                self.both(r, a, b, False, tol)

    def test_remote_thin_slanted_polygon_and_positive_overlap(self):
        # Local coordinates (u,v) -> (3u-4v,4u+3v). Physical distance
        # to long side is 5*|v|. All values are exact binary fractions.
        def p(u, v):
            return 3*u-4*v, 4*u+3*v
        h = hatch()
        ring = [p(u, v) for u, v in rectangle(-2, 0, 2, 1/8)]
        h.paths.add_polyline_path(ring, flags=1)
        r = reopen(h)
        for k in (10, 2**36):
            for v, expected in ((-1/32, False), (0, True), (1/64, False),
                                (1/32, False), (1/16, True), (1/8, True)):
                self.both(r, p(-k, v), p(3*k, v), expected, 5/32)
        self.both(r, ring[0], ring[0], False)

    def test_remote_line_through_concentric_clearance_bands(self):
        for inner, want in ((4.99, False), (4.97, True)):
            h = hatch()
            for i, radius in enumerate((5, inner)):
                h.paths.add_edge_path(flags=int(i == 0)).add_arc(
                    (0, 0), radius, 17, 377, ccw=not i)
            r = reopen(h)
            self.both(r, (-3e12, -4e12), (3e12, 4e12), want)
            self.both(r, (0, 0), (1, 1), False)
            self.both(r, (6, 8), (3e12, 4e12), False)

    def test_oblique_disk_scale_sweep(self):
        rng = random.Random(260720)
        for phase in (0, 137):
            r = disk(phase)
            for scale in (1e4, 1e7, 1e9, 1e11, 1e12):
                for j in range(18):
                    theta = math.atan2(4, 3) if not j else rng.uniform(-math.pi, math.pi)
                    c, s = math.cos(theta), math.sin(theta)
                    for depth in (0, .5, .95, .999, 1.001, 1.05, 1.5, 3):
                        d = 5-TOL*depth
                        m = (7., scale/3, scale)[j % 3]
                        a = -scale*c-d*s, -scale*s+d*c
                        b = m*c-d*s, m*s+d*c
                        self.both(r, a, b, disk_truth(a, b))
