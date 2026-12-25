"""Seeded transformations of an independently specified chain of wall returns."""
import io
import math
import random
import unittest

import ezdxf

from saturncad.openings import infer_openings


def fixture(seed, unit=4, factor=1., offset=0j, mirror=1, theta=0., negative_ocs=False):
    """Three clear openings, in physical mm. Inputs use different WCS and OCS frames."""
    rng = random.Random(seed)
    direction = complex(math.cos(theta), math.sin(theta))
    doc = ezdxf.new('R2013', units=unit)
    m = doc.modelspace()
    items = []

    def wcs(x, y):
        return offset + direction * complex(x, mirror*y)

    def pos(x, y, sign=1):
        p = wcs(x, y) / factor
        return sign * p.real, p.imag

    def line(p, q):
        coords = [pos(*p), pos(*q)]
        if rng.random() < .5:
            coords.reverse()
        items.append(('LINE', coords))

    def leaf(x, radius, sense, opening):
        sign = -1 if negative_ocs else 1
        v = math.radians(opening)
        line((x, 0), (x + radius * math.cos(v), radius * math.sin(v)))
        # Convert two independently constructed WCS radius vectors into the
        # circle's OCS, swapping them if reflection reverses angular order.
        start = 0 if sense > 0 else 180
        a, b = sorted((start, opening))
        if mirror * sign < 0:
            a, b = b, a

        def ocs_angle(t):
            d = direction * complex(math.cos(math.radians(t)), mirror*math.sin(math.radians(t)))
            return math.degrees(math.atan2(d.imag, sign*d.real)) % 360

        items.append(('ARC', (pos(x, 0, sign), radius / factor, ocs_angle(a), ocs_angle(b), sign)))

    depth = rng.choice([100., 120., 180., 240., 300.])
    lower = rng.choice([0., -depth/2, -depth])
    upper = lower + depth
    width = rng.uniform(720., 1150.)
    a, b = rng.uniform(580., 930.), rng.uniform(620., 980.)
    left = width + 2700.
    right = left + a + b
    jamb, far = right + 2200., right + 4200.
    for x, y in [(-3200, 0), (width, left), (right, jamb), (far, far+2700)]:
        for p, q in [((x, lower), (y, lower)), ((y, upper), (x, upper)),
                     ((x, lower), (x, upper)), ((y, lower), (y, upper))]:
            line(p, q)
    leaf(0, width, 1, rng.uniform(48., 126.))
    leaf(left, a, 1, 90.)
    leaf(right, b, -1, 90.)
    for fraction in (.22, .50, .78):
        level = lower + depth * fraction
        line((jamb, level), (far, level))
    rng.shuffle(items)
    for i, (kind, args) in enumerate(items):
        layer = {'layer': f'{(seed + 17*i) % 11:02d}'}
        if kind == 'LINE':
            m.add_line(*args, dxfattribs=layer)
        else:
            center, radius, start, end, sign = args
            m.add_arc(center, radius, start, end,
                      dxfattribs={**layer, 'extrusion': (0, 0, sign)})
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return ezdxf.read(stream), dict(depth=depth, single=width, double=a+b, hinges=[
        wcs(0, 0), wcs(left, 0), wcs(right, 0)])


class Metamorphic(unittest.TestCase):
    def evaluate(self, seed, **options):
        doc, expected = fixture(seed, **options)
        r = infer_openings(doc, tolerance_mm=.01)
        s = r['summary']
        self.assertFalse(s['limits'])
        self.assertEqual(s['by_kind'], {'door_opening': 2, 'wall_segment': 4, 'window_band': 1})
        self.assertEqual((s['single_doors'], s['double_doors'], s['door_leaves']), (1, 1, 3))
        self.assertEqual(s['linked_wall_segments'], 4)
        self.assertEqual(r['units']['mm_per_unit'], options.get('factor', 1.))
        actual_hinges = []
        for row in r['features']:
            p = row['parameters']
            if row['kind'] == 'door_opening':
                expected_width = expected['single' if p['leaf_count'] == 1 else 'double']
                self.assertAlmostEqual(p['measured_span_mm'], expected_width, delta=.001)
                self.assertAlmostEqual(p['wall_depth_mm'], expected['depth'], delta=.001)
                for leaf in p['leaves']:
                    self.assertEqual(leaf['open_stroke'], 'exact')
                    self.assertFalse(leaf['closed_edges'])
                    actual_hinges.append(complex(*leaf['hinge_mm']))
            elif row['kind'] == 'window_band':
                self.assertEqual(p['rail_count'], 3)
                self.assertAlmostEqual(p['measured_span_mm'], 2000., delta=.001)
                self.assertAlmostEqual(p['wall_depth_mm'], expected['depth'], delta=.001)
            else:
                self.assertAlmostEqual(p['depth_mm'], expected['depth'], delta=.001)
        for hinge in expected['hinges']:
            self.assertLess(min(abs(hinge - p) for p in actual_hinges), .001)

    def test_metric_and_imperial_mirror_and_alternate_normal(self):
        for unit, factor in ((1, 25.4), (2, 304.8), (4, 1.), (5, 10.), (6, 1000.)):
            for orientation in (-1, 1):
                with self.subTest(unit=unit, mirror=orientation):
                    self.evaluate(70 + unit, unit=unit, factor=factor, theta=-.8521,
                                  mirror=orientation, negative_ocs=(orientation == 1),
                                  offset=complex(1.2e7, -4.3e6))

    def test_seeded_rotations_and_large_displacements(self):
        rng = random.Random(170314)
        for i in range(48):
            with self.subTest(i=i):
                theta = rng.uniform(-math.pi, math.pi)
                self.evaluate(i, theta=theta, mirror=rng.choice([-1, 1]),
                              negative_ocs=rng.choice([False, True]),
                              offset=complex(rng.uniform(-1e9, 1e9), rng.uniform(-1e9, 1e9)))

    def test_angular_seams(self):
        for deg in (0, 1e-10, 90, 179.99999999, 180, 270, 359.999999):
            with self.subTest(deg=deg):
                self.evaluate(20, theta=math.radians(deg))

    def test_disjoint_long_walls_are_spatially_bounded(self):
        d = ezdxf.new(units=4)
        m = d.modelspace()
        for i in range(1200):
            # Same x extents for every face. A naive all-pairs pass would
            # consider over 11 million combinations among 4,800 segments.
            y = i * 5000.
            m.add_lwpolyline([(0, y), (6100, y), (6100, y+180), (0, y+180)], close=True)
        buf = io.StringIO()
        d.write(buf)
        buf.seek(0)
        r = infer_openings(ezdxf.read(buf), tolerance_mm=.01)
        self.assertEqual(r['summary']['by_kind'], {'wall_segment': 1200})
        self.assertFalse(r['summary']['limits'])
        self.assertLess(r['summary']['probes'], 250 * 1200)
