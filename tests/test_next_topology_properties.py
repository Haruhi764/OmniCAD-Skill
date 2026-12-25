"""Independent geometric oracles and metamorphic tests, with fixed seeds."""
from collections import Counter
import io
import json
import math
import random
import unittest
from itertools import combinations

import ezdxf

from saturncad.topology import inspect_topology
from saturncad.topology_entities import Budget, paths
from saturncad.topology_geometry import box_pairs


def inspect(doc, **opts):
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    result = inspect_topology(ezdxf.read(stream), **opts)
    json.dumps(result, allow_nan=False)
    return result


def orient(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def proper_cross(a, b, c, d):
    return orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0


class TopologyProperties(unittest.TestCase):
    def test_sweep_against_exhaustive_boxes_with_ties(self):
        rng = random.Random(124676)
        for _ in range(18):
            boxes = []
            for i in range(110):
                x, y = rng.randrange(50), rng.randrange(50)
                boxes.append((x, y, x + rng.randrange(9), y + rng.randrange(9)))
            boxes += [(0, 0, 0, 50), (1, 1, 2, 2)] * 3
            expected = set()
            for i, j in combinations(range(len(boxes)), 2):
                a, b = boxes[i], boxes[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    expected.add((i, j))
            actual = [tuple(sorted(pair)) for pair in box_pairs(boxes)]
            self.assertEqual(len(actual), len(expected))
            self.assertEqual(set(actual), expected)

    def test_shuffled_parabolas_integer_crossing_oracle(self):
        # Distinct integer points on this parabola contain no collinear triples.
        rng = random.Random(9571)
        doc = ezdxf.new(units=4)
        expected = set()
        for k in range(36):
            vertices = [(x, x * x) for x in range(-5, 6)]
            rng.shuffle(vertices)
            if k % 3 == 0:
                vertices.reverse()
            name = f'P{k}'
            doc.modelspace().add_lwpolyline(vertices, close=bool(k % 2), dxfattribs={'layer': name})
            segments = list(zip(vertices, vertices[1:] + (vertices[:1] if k % 2 else [])))
            for i, j in combinations(range(len(segments)), 2):
                if proper_cross(*segments[i], *segments[j]):
                    expected.add((name, i, j))
        report = inspect(doc, max_findings=4000)
        self.assertTrue(report['complete'])
        actual = [(finding['refs'][0]['layer'], *sorted(r['segment'] for r in finding['refs']))
                  for finding in report['findings'] if finding['code'] == 'self_intersection']
        self.assertGreater(len(expected), 250)
        self.assertEqual(len(actual), len(expected))
        self.assertEqual(set(actual), expected)
        self.assertNotIn('self_touch', report['by_code'])

    def test_random_arc_cut_oracle_including_wrap_and_major_sweeps(self):
        rng = random.Random(73021)
        doc = ezdxf.new(units=4)
        expected, names = [], []
        for i in range(150):
            # Horizontal chord roots from sin(theta), independent of the
            # line-circle projection and directed-arc predicates under test.
            start = rng.uniform(-540, 540)
            sweep = rng.uniform(3, 357)
            r = rng.uniform(1, 15)
            y = rng.uniform(-.98, .98) * r
            name = f'A{i}'
            names.append(name)
            d = {'layer': name}
            doc.modelspace().add_arc((0, 0), r, start, start + sweep, dxfattribs=d)
            doc.modelspace().add_line((-20, y), (20, y), dxfattribs=d)
            angle = math.degrees(math.asin(y / r))
            for a in (angle, 180 - angle):
                if (a - start) % 360 < sweep:
                    expected.append((name, round(r * math.cos(math.radians(a)), 8)))
        report = inspect(doc, boundary_layers=names)
        actual = [(row['refs'][0]['layer'], round(row['at'][0], 8))
                  for row in report['findings'] if row['code'] == 'boundary_intersection']
        self.assertTrue(report['complete'])
        self.assertEqual(sorted(actual), sorted(expected))

    def test_random_circle_pairs_by_squared_integer_distance(self):
        rng = random.Random(4231)
        doc = ezdxf.new(units=4)
        names, expected = [], {}
        for i in range(180):
            r1, r2 = rng.randint(2, 16), rng.randint(2, 16)
            x, y = rng.randint(1, 25), rng.randint(-15, 15)
            name = f'C{i}'
            names.append(name)
            doc.modelspace().add_circle((0, 0), r1, dxfattribs={'layer': name})
            doc.modelspace().add_circle((x, y), r2, dxfattribs={'layer': name})
            if (r1-r2)**2 < x*x + y*y < (r1+r2)**2:
                expected[name] = (r1, r2, x, y)
        report = inspect(doc, boundary_layers=names)
        self.assertTrue(report['complete'])
        hits = [row for row in report['findings'] if row['code'] == 'boundary_intersection']
        self.assertEqual(len(hits), 2 * len(expected))
        self.assertEqual({row['refs'][0]['layer'] for row in hits}, set(expected))
        for row in hits:
            r1, r2, x, y = expected[row['refs'][0]['layer']]
            u, v = row['at'][:2]
            self.assertAlmostEqual(math.hypot(u, v), r1, places=11)
            self.assertAlmostEqual(math.hypot(u - x, v - y), r2, places=11)

    def test_tangent_count_after_rotations_and_large_translations(self):
        rng = random.Random(500)
        for offset in (0., 1e6, 1e12):
            doc = ezdxf.new(units=4)
            m = doc.modelspace()
            names = []
            for k in range(35):
                t = rng.uniform(-4, 4)
                u = complex(math.cos(t), math.sin(t))

                def point(p):
                    w = complex(offset, offset) + p * u
                    return w.real, w.imag

                name = f'T{k}'
                names.append(name)
                d = {'layer': name}
                m.add_circle(point(0), 2, dxfattribs=d)
                m.add_circle(point(5), 3, dxfattribs=d)
                m.add_line(point(-2 + 2j), point(2 + 2j), dxfattribs=d)
            report = inspect(doc, boundary_layers=names)
            self.assertEqual(report['by_code'], {'boundary_touch': 70, 'open_boundary': 70})
            self.assertTrue(report['complete'])

    def test_seeded_closed_chain_rotations_reversal_and_reflection(self):
        rng = random.Random(41431)
        doc = ezdxf.new(units=4)
        for k in range(40):
            angles = sorted(rng.sample(range(360), 9))
            vertices = [(round(50 * math.cos(math.radians(t)), 4),
                         round(50 * math.sin(math.radians(t)), 4),
                         rng.choice([0, .25, -.5, 1, 2])) for t in angles]
            i = rng.randrange(len(vertices))
            flipped = [(vertices[j][0], vertices[j][1], -vertices[j - 1][2])
                       for j in reversed(range(len(vertices)))]
            for points in (vertices, flipped[i:] + flipped[:i]):
                doc.modelspace().add_lwpolyline(points, close=True, format='xyb',
                                                dxfattribs={'layer': f'R{k}'})
        report = inspect(doc, max_findings=4000)
        self.assertTrue(report['complete'])
        self.assertEqual(report['by_code']['duplicate'], 40)
        by_handle = {}
        for row in report['findings']:
            if row['code'].startswith('self_'):
                h = row['refs'][0]['handle']
                by_handle.setdefault(h, []).append((row['code'], *(round(v, 6) for v in row['at'])))
        for row in report['findings']:
            if row['code'] == 'duplicate':
                a, b = (ref['handle'] for ref in row['refs'])
                self.assertEqual(sorted(by_handle.get(a, [])), sorted(by_handle.get(b, [])))

    def test_physical_units_and_dimensionless_scale(self):
        for code, mm in ((1, 25.4), (2, 304.8), (4, 1.), (5, 10.), (6, 1000.),
                         (7, 1e6), (13, .001), (21, 1200000 / 3937)):
            for scale in (1e-7, 1., 1e7):
                with self.subTest(code=code, scale=scale):
                    doc = ezdxf.new(units=code)
                    m = doc.modelspace()
                    u = scale / mm
                    m.add_line((0, 0), (u, 0))
                    m.add_line((1.005 * u, 0), (2 * u, 0))
                    m.add_line((2.011 * u, 0), (3 * u, 0))
                    m.add_lwpolyline([(10*u, 0, 1), (14*u, 0, 0), (12*u, u, 0),
                                      (12*u, -3*u, 0)], format='xyb')
                    r = inspect(doc, tolerance_mm=.01 * scale)
                    self.assertTrue(r['complete'])
                    self.assertEqual(r['by_code'], {'self_intersection': 1, 'micro_gap': 1})
                    self.assertAlmostEqual(r['tolerance_model'] / u, .01)
                    self.assertAlmostEqual(r['findings'][-1]['distance_mm'] / scale, .005)
                    self.assertAlmostEqual(r['findings'][0]['at'][1] / u, -2.)

    def test_shared_arc_root_under_large_translation(self):
        rng = random.Random(29)
        chains = []
        for _ in range(140):
            chains.append([(round(10 * math.cos(t), 6), round(10 * math.sin(t), 6),
                            rng.choice((-.5, .5, 1, 2, 0, .2)))
                           for t in sorted(rng.sample(range(1, 359), 7))])

        def pairs(offset):
            doc = ezdxf.new(units=4)
            for k, points in enumerate(chains):
                doc.modelspace().add_lwpolyline(
                    [(offset + x, offset + y, b) for x, y, b in points],
                    close=True, format='xyb', dxfattribs={'layer': f'P{k}'})
            r = inspect(doc, max_findings=2000)
            self.assertTrue(r['complete'])
            # At very large offsets the crossing/touch distinction can
            # become uncertain. Compare contact multiplicity per edge pair.
            return Counter((row['refs'][0]['layer'], *sorted(p['segment'] for p in row['refs']))
                           for row in r['findings'] if row['code'] in ('self_intersection', 'self_touch'))

        baseline = pairs(0.)
        self.assertGreater(sum(baseline.values()), 500)
        for origin in (1e5, 1e9, 1e12):
            self.assertEqual(pairs(origin), baseline)

    def test_local_resolution_not_a_global_fuzz_factor(self):
        doc = ezdxf.new(units=4)
        m = doc.modelspace()
        for offset in (0., 1e6, 1e12):
            m.add_line((offset, 0), (offset + 1, 0))
            m.add_line((offset + 1.005, 0), (offset + 2, 0))
        m.add_line((1e15, 0), (1e15 + 1, 0))
        r = inspect(doc)
        self.assertFalse(r['complete'])
        self.assertEqual(r['by_code']['resolution_limit'], 1)
        self.assertEqual(r['by_code']['micro_gap'], 3)
        self.assertNotIn('zero_length', r['by_code'])
        self.assertGreater(r['resolution']['max_epsilon_mm'], .01)
        for candidate in r['findings']:
            if candidate['code'] == 'micro_gap':
                self.assertFalse(candidate['sub_resolution'])
                self.assertLessEqual(abs(candidate['distance_mm'] - .005), candidate['epsilon_mm'])

    def test_exact_threshold_and_nearest_unmatched(self):
        doc = ezdxf.new(units=4)
        m = doc.modelspace()
        m.add_line((-1, 0), (0, 0))
        m.add_line((.01, 0), (1, 0))
        m.add_line((0, 1), (0, 0.002))
        m.add_line((0, .002), (1, 1))
        m.add_line((0, 2), (-1, 2))
        m.add_line((math.nextafter(.01, 1.), 2), (1, 2))
        r = inspect(doc)
        self.assertEqual(r['by_code'], {'micro_gap': 1})
        self.assertEqual(r['findings'][0]['distance_mm'], .01)

    def test_large_origin_near_collinear_and_almost_tangent(self):
        doc = ezdxf.new(units=4)
        m = doc.modelspace()
        x = float(2**32)
        m.add_line((x, x), (x + 1e6, x + 1e6))
        m.add_line((x, x + .00001), (x + 1e6, x + 1e6 - .00001))
        m.add_circle((0, 0), 10)
        m.add_line((-1, 9.99999), (1, 9.99999))
        r = inspect(doc, boundary_layers='0')
        self.assertEqual(r['by_code']['boundary_intersection'], 3)
        self.assertNotIn('boundary_touch', r['by_code'])

    def test_zero_width_aabbs_and_sweep_budget(self):
        doc = ezdxf.new(units=4)
        m = doc.modelspace()
        for i in range(3000):
            m.add_line((0, i), (100, i))
        r = inspect(doc, boundary_layers='0', max_candidates=5, max_findings=3)
        self.assertEqual(r['counts']['candidate_pairs'], 0)
        self.assertEqual(r['counts']['findings_dropped'], 5997)
        self.assertEqual(r['coverage']['reasons'], {'max_findings': 1})
        self.assertEqual(r['by_code'], {'open_boundary': 6000})

    def test_dense_input_respects_caps(self):
        doc = ezdxf.new(units=4)
        for i in range(1000):
            doc.modelspace().add_line((-1, -i), (1, i))
        r = inspect(doc, boundary_layers='0', max_candidates=123, max_findings=4)
        self.assertEqual(r['counts']['candidate_pairs'], 123)
        self.assertEqual(r['by_code']['boundary_intersection'], 123)
        self.assertEqual(len(r['findings']), 4)
        self.assertEqual(r['status'], 'incomplete')
        self.assertEqual(r['coverage']['reasons'], {'max_candidates': 1, 'max_findings': 1})
        self.assertNotIn('open_boundary', r['by_code'])

    def test_curve_budget_before_large_subdivision(self):
        doc = ezdxf.new(units=4)
        doc.modelspace().add_ellipse((0, 0), (1e8, 0), .25)
        r = inspect(doc, max_segments=10)
        self.assertEqual(r['coverage']['reasons'], {'max_segments': 1})
        self.assertEqual(r['counts']['segments'], 0)

    def test_deviation_against_parametric_curve_oracles(self):
        def distance(p, a, b):
            v = b - a
            u = min(1., max(0., ((p - a) / v).real))
            return abs(p - (a + u * v))

        doc = ezdxf.new(units=4)
        m = doc.modelspace()
        m.add_ellipse((1, -2), (3, 4), ratio=.07)
        controls = [-5+1j, 4+17j, -3-9j, 2+3j]
        m.add_open_spline([(p.real, p.imag) for p in controls])
        buf = io.StringIO()
        doc.write(buf)
        buf.seek(0)
        shapes = ezdxf.read(buf).modelspace()
        for index, entity in enumerate(shapes):
            path = next(paths(entity, Budget(5000), .01))
            self.assertAlmostEqual(path.approximation, .00125)
            for k in range(401):
                t = k / 400
                if index == 0:
                    p = 1-2j + (3+4j) * (math.cos(math.tau*t) + .07j*math.sin(math.tau*t))
                else:
                    p = sum(math.comb(3, i) * t**i * (1-t)**(3-i) * v
                            for i, v in enumerate(controls))
                self.assertLessEqual(min(distance(p, e.a, e.b) for e in path.edges),
                                     path.approximation + 1e-12)

    def test_unresolvable_curvature_is_not_straightened(self):
        doc = ezdxf.new(units=4)
        doc.modelspace().add_lwpolyline([(0, 0, 1e-12), (1, 0, 0)], format='xyb')
        r = inspect(doc)
        self.assertEqual(r['status'], 'incomplete')
        self.assertIn('curve_resolution', r['coverage']['reasons'])
        self.assertNotIn('zero_length', r['by_code'])
