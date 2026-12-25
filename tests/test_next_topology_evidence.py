"""Labelled, synthetic fixtures shared by the standalone RC4 comparison."""
import io
import unittest

import ezdxf

from saturncad.topology import inspect_topology


def labelled_pairs():
    doc = ezdxf.new('R2013', units=4)
    m = doc.modelspace()
    cases = []

    def label(name, expected, a, b):
        cases.append(dict(case=name, duplicate=expected, handles=[a.dxf.handle, b.dxf.handle]))

    label('line_reversal', True, m.add_line((0, 0), (3, 4)), m.add_line((3, 4), (0, 0)))
    label('different_layers', False,
          m.add_line((10, 0), (11, 0), dxfattribs={'layer': 'A'}),
          m.add_line((10, 0), (11, 0), dxfattribs={'layer': 'B'}))
    label('different_elevations', False, m.add_circle((20, 0, 1), 2), m.add_circle((20, 0, 2), 2))
    label('arc_wrap', True, m.add_arc((30, 0), 2, -30, 90), m.add_arc((30, 0), 2, 330, 450))
    label('complementary_arcs', False,
          m.add_arc((40, 0), 2, 0, 180), m.add_arc((40, 0), 2, 180, 360))
    label('cyclic_bulged_reversal', True,
          m.add_lwpolyline([(50, 0, 1), (54, 0, 0), (54, 2, 0), (50, 2, 0)],
                           format='xyb', close=True),
          m.add_polyline2d([(54, 2, 0), (54, 0, -1), (50, 0, 0), (50, 2, 0)],
                           format='xyb', close=True))
    label('chord_not_arc', False, m.add_line((60, 0), (62, 0)),
          m.add_lwpolyline([(60, 0, .5), (62, 0, 0)], format='xyb'))
    label('single_edge_polyline', True, m.add_line((70, 0), (71, 1)),
          m.add_lwpolyline([(71, 1), (70, 0)]))
    label('equal_circles', True, m.add_circle((80, 0), 2), m.add_circle((80, 0), 2))
    label('circle_and_full_arc', True, m.add_circle((90, 0), 2), m.add_arc((90, 0), 2, 0, 360))
    label('different_bulge_signs', False,
          m.add_lwpolyline([(100, 0, .25), (102, 0, 0)], format='xyb'),
          m.add_lwpolyline([(100, 0, -.25), (102, 0, 0)], format='xyb'))
    label('same_projected_line_other_plane', False,
          m.add_line((110, 0, 1), (112, 2, 1)), m.add_line((110, 0, 2), (112, 2, 2)))
    return doc, cases


def strips(count):
    doc = ezdxf.new('R2013', units=4)
    m = doc.modelspace()
    for i in range(count):
        y = i * 3
        m.add_lwpolyline([(0, y), (100, y), (100, y+1), (0, y+1)], close=True)
    return doc


def challenge():
    doc = ezdxf.new('R2013', units=4)
    m = doc.modelspace()
    m.add_line((0, 0), (0, 0))
    m.add_line((1, 0), (2, 0))
    m.add_line((2.005, 0), (3, 0))
    m.add_line((10, 0), (11, 1))
    m.add_line((10, 1), (11, 0))
    m.add_lwpolyline([(20, 0, 1), (24, 0, 0), (22, 1, 0), (22, -3, 0)], format='xyb')
    m.add_lwpolyline([(30, 0, -1), (34, 0, 0), (32, 1, 0), (32, -3, 0)], format='xyb')
    h = m.add_hatch()
    h.paths.add_polyline_path([(40, 0), (44, 0), (42, .005)], is_closed=False)
    return doc


def roundtrip(doc):
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return ezdxf.read(stream)


class EvidenceTests(unittest.TestCase):
    def test_labelled_pairs(self):
        doc, cases = labelled_pairs()
        expected = {frozenset(case['handles']) for case in cases if case['duplicate']}
        report = inspect_topology(roundtrip(doc))
        self.assertTrue(report['complete'])
        actual = [frozenset(ref['handle'] for ref in row['refs']) for row in report['findings']
                  if row['code'] == 'duplicate']
        self.assertEqual(len(actual), 6)
        self.assertEqual(set(actual), expected)
        self.assertEqual(report['by_code'], {'duplicate': 6})

    def test_inner_checks_and_negative_controls(self):
        report = inspect_topology(roundtrip(challenge()))
        self.assertEqual(report['by_code'], dict(zero_length=1, micro_gap=1,
                                                 self_intersection=1, boundary_gap=1))
        hits = [row['at'] for row in report['findings'] if row['code'] == 'self_intersection']
        self.assertEqual(hits, [[22., -2., 0.]])

    def test_overlapping_x_disjoint_y(self):
        report = inspect_topology(roundtrip(strips(512)), boundary_layers=['0'])
        self.assertEqual(report['status'], 'no_findings')
        self.assertEqual(report['counts']['candidate_pairs'], 4 * 512)
