"""Small, hand-authored plan fragments. All detections run after DXF round trip."""
import io
import json
import math
import unittest

import ezdxf

from saturncad.openings import infer_openings
from saturncad.semantics import impact_for


def reopen(doc):
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return ezdxf.read(stream)


def kind(report, name):
    return [row for row in report['features'] if row['kind'] == name]


class Openings(unittest.TestCase):
    def setUp(self):
        self.doc = ezdxf.new('R2013', units=4)
        self.m = self.doc.modelspace()

    def line(self, p, q, **attribs):
        return self.m.add_line(p, q, dxfattribs=attribs).dxf.handle

    def walls(self, width=900, lo=-100, hi=100, caps=True):
        ends = []
        for a, b in [(-1800, 0), (width, width + 2100)]:
            ends += [self.line((a, lo), (b, lo)), self.line((b, hi), (a, hi))]
            if caps:
                ends += [self.line((a, hi), (a, lo)), self.line((b, lo), (b, hi))]
        return ends

    def inspect(self, **kwargs):
        r = infer_openings(reopen(self.doc), tolerance_mm=.01, **kwargs)
        self.assertTrue(r['requires_review'])
        self.assertEqual(r['schema'], 'saturncad.semantics.v1')
        self.assertEqual(r, json.loads(json.dumps(r, allow_nan=False)))
        self.assertEqual(len({f['id'] for f in r['features']}), len(r['features']))
        self.assertEqual(sum(r['summary']['by_kind'].values()), len(r['features']))
        self.assertEqual(sum(r['summary']['by_confidence'].values()), len(r['features']))
        self.assertEqual(r['summary']['feature_count'], len(r['features']))
        for row in r['features']:
            self.assertTrue(row['members'])
            self.assertFalse(set(row['support']) & set(row['members']))
            self.assertTrue(row['evidence'])
            self.assertTrue(row['uncertainties'])
        return r

    def test_single_both_radii_two_wall_solids_and_impact(self):
        walls = self.walls()
        opened = self.line((0, 900), (0, 0))
        closed = self.line((0, 0), (900, 0))
        arc = self.m.add_arc((0, 0), 900, 0, 90).dxf.handle
        r = self.inspect()
        self.assertEqual(r['summary']['by_kind'], {'door_opening': 1, 'wall_segment': 2})
        door = kind(r, 'door_opening')[0]
        self.assertEqual(set(door['members']), {arc, opened, closed})
        self.assertEqual(set(door['support']), {walls[i] for i in (0, 1, 3, 4, 5, 6)})
        self.assertEqual(door['confidence'], 'high')
        p = door['parameters']
        self.assertFalse(p['wall_cut_verified'])
        self.assertEqual(p['measured_span_mm'], 900)
        self.assertEqual(p['wall_depth_mm'], 200)
        self.assertTrue(p['paired_faces'])
        self.assertEqual(p['leaves'][0]['closed_edges'], [dict(handle=closed, segment=0)])
        self.assertEqual(p['leaves'][0]['open_edges'], [dict(handle=opened, segment=0)])
        self.assertEqual(p['leaves'][0]['hinge_mm'], [0., 0.])
        self.assertEqual(p['boundaries'][0]['terminal_points_mm'], [[0., -100.], [0., 100.]])
        self.assertEqual(p['boundaries'][1]['terminal_points_mm'], [[900., -100.], [900., 100.]])
        self.assertEqual(r['summary']['linked_wall_segments'], 2)
        changed = impact_for(json.loads(json.dumps(r)), opened.lower())
        self.assertEqual(changed['feature_ids'], [door['id']])
        self.assertIn(walls[4], changed['peer_handles'])
        self.assertFalse(changed['search_limited'])

    def test_single_leaf_away_from_quarter_turn_and_no_drawn_closed_edge(self):
        self.walls(lo=0, hi=180, caps=False)
        theta = math.radians(-68)
        self.line((900 * math.cos(theta), 900 * math.sin(theta)), (0, 0))
        self.m.add_arc((0, 0), 900, 292, 360)
        r = self.inspect()
        door = kind(r, 'door_opening')[0]
        leaf = door['parameters']['leaves'][0]
        self.assertAlmostEqual(leaf['swing_deg'], -68.)
        self.assertEqual(leaf['closed_edges'], [])
        self.assertIn('closed_edge_inferred', door['uncertainties'])
        self.assertEqual(leaf['closed_tip_mm'], [900., 0.])

    def test_two_unequal_leaves_share_one_opening(self):
        self.walls(1540)
        self.line((0, 0), (0, 900))
        self.line((1540, 0), (1540, 640))
        self.m.add_arc((0, 0), 900, 0, 90)
        self.m.add_arc((1540, 0), 640, 90, 180)
        r = self.inspect()
        self.assertEqual(r['summary']['single_doors'], 0)
        self.assertEqual(r['summary']['double_doors'], 1)
        self.assertEqual(r['summary']['door_leaves'], 2)
        self.assertEqual(len(kind(r, 'door_opening')), 1)
        p = kind(r, 'door_opening')[0]['parameters']
        self.assertEqual(p['meeting_error_mm'], 0.)
        self.assertEqual(p['measured_span_mm'], 1540.)
        self.assertEqual([leaf['closed_tip_mm'] for leaf in p['leaves']], [[900., 0.]] * 2)
        self.assertEqual(sorted(leaf['swing_deg'] for leaf in p['leaves']), [-90., 90.])

    def test_double_clearance_and_opposite_sides_are_explicit(self):
        self.walls(1606)
        self.line((0, 0), (0, 800))
        self.line((1606, 0), (1606, -800))
        self.m.add_arc((0, 0), 800, 0, 90)
        self.m.add_arc((1606, 0), 800, 180, 270)
        door = kind(self.inspect(), 'door_opening')[0]
        self.assertEqual(door['parameters']['leaf_count'], 2)
        self.assertEqual(door['parameters']['meeting_error_mm'], 6)
        self.assertIn('opposite_swing_sides', door['uncertainties'])
        self.assertIn('meeting_clearance', door['uncertainties'])
        self.assertNotEqual(door['confidence'], 'high')

    def test_bulged_sector_preserves_segment_identity(self):
        self.walls()
        sector = self.m.add_lwpolyline([(0, 0, 0), (0, 900, -math.tan(math.pi / 8)),
                                        (900, 0, 0)], format='xyb', close=True)
        r = self.inspect()
        row = kind(r, 'door_opening')[0]
        self.assertEqual(row['members'], [sector.dxf.handle])
        leaf = row['parameters']['leaves'][0]
        self.assertEqual(leaf['arc']['segment'], 1)
        self.assertEqual(leaf['open_edges'][0]['segment'], 0)
        self.assertEqual(leaf['closed_edges'][0]['segment'], 2)
        self.assertAlmostEqual(leaf['swing_deg'], 90.)

    def test_two_single_terminating_lines_weaker_than_paired_wall(self):
        self.line((-2000, 0), (0, 0))
        self.line((900, 0), (2000, 0))
        self.m.add_arc((0, 0), 900, 0, 90)
        self.line((0, 0), (0, 900))
        row = kind(self.inspect(), 'door_opening')[0]
        self.assertEqual(row['confidence'], 'medium')
        self.assertIsNone(row['parameters']['wall_depth_mm'])
        self.assertIn('single_wall_trace', row['uncertainties'])

    def test_inset_hinge_measured_span_is_not_twice_the_radius(self):
        self.walls(1000)
        self.m.add_arc((50, 0), 900, 0, 90)
        self.line((50, 0), (50, 900))
        row = kind(self.inspect(), 'door_opening')[0]
        self.assertEqual(row['parameters']['nominal_span_mm'], 900)
        self.assertEqual(row['parameters']['measured_span_mm'], 1000)
        self.assertIn('hinge_or_leaf_inset', row['uncertainties'])
        self.assertEqual(row['confidence'], 'medium')

    def test_outlined_and_trimmed_leaf_are_not_exact_strokes(self):
        self.walls()
        self.m.add_arc((0, 0), 900, 0, 90)
        self.m.add_lwpolyline([(-20, 0), (20, 0), (20, 900), (-20, 900)], close=True)
        row = kind(self.inspect(), 'door_opening')[0]
        self.assertIn('capped_leaf_outline', row['evidence'])
        self.assertEqual(row['parameters']['leaves'][0]['open_stroke'], 'outlined')
        self.assertNotEqual(row['confidence'], 'high')
        self.setUp()
        self.walls()
        self.m.add_arc((0, 0), 900, 0, 90)
        self.line((0, 30), (0, 870))
        row = kind(self.inspect(), 'door_opening')[0]
        self.assertIn('shortened_radius_stroke', row['uncertainties'])
        self.assertEqual(row['parameters']['leaves'][0]['open_end_error_mm'], 30)

    def test_split_wall_and_leaf_are_connected_by_actual_segments(self):
        for y in (-100, 100):
            for a, b in ((-1800, -800), (-800, 0), (900, 1700), (1700, 3000)):
                self.line((b, y), (a, y))
        self.line((0, 0), (0, 300))
        self.line((0, 900), (0, 300))
        self.m.add_arc((0, 0), 900, 0, 90)
        r = self.inspect()
        self.assertEqual(r['summary']['linked_wall_segments'], 2)
        self.assertEqual(len(kind(r, 'door_opening')[0]['parameters']['leaves'][0]['open_edges']), 2)
        self.assertEqual(sorted(w['parameters']['length_mm'] for w in kind(r, 'wall_segment')
                                if w['parameters']['linked_openings']), [1800., 2100.])

    def test_window_rails_across_real_wall_break(self):
        walls = self.walls(width=1800)
        rails = []
        for y in (-35, 0, 35):
            rails.append(self.line((0, y), (900, y)))
            rails.append(self.line((900, y), (1800, y)))
        self.line((900, -50), (900, 50))
        r = self.inspect()
        self.assertEqual(r['summary']['by_kind'], {'wall_segment': 2, 'window_band': 1})
        row = kind(r, 'window_band')[0]
        self.assertEqual(set(row['members']), set(rails))
        self.assertTrue(set(row['support']) < set(walls))
        self.assertEqual(row['parameters']['rail_count'], 3)
        self.assertEqual(row['parameters']['wall_depth_mm'], 200)
        self.assertEqual(row['parameters']['measured_span_mm'], 1800)
        self.assertIn('glazing_or_other_infill', row['uncertainties'])

    def test_empty_gap_and_single_center_mark_are_untyped(self):
        self.walls()
        r = self.inspect()
        self.assertEqual(r['summary']['by_kind'], {'wall_gap': 1, 'wall_segment': 2})
        self.line((0, 0), (900, 0))
        r = self.inspect()
        self.assertFalse(kind(r, 'window_band'))
        weak = kind(r, 'band_candidate')[0]
        self.assertIn('single_stroke_may_be_centerline', weak['uncertainties'])
        self.assertEqual(weak['confidence'], 'low')

    def test_overlay_with_uninterrupted_wall_never_claims_a_cut(self):
        for y in (-100, 100):
            self.line((-2500, y), (3700, y))
        for x in (0, 1800):
            self.line((x, -100), (x, 100))
        for y in (-35, 35):
            self.line((0, y), (1800, y))
        r = self.inspect()
        self.assertFalse(kind(r, 'window_band'))
        weak = kind(r, 'band_candidate')[0]
        self.assertEqual(len(weak['parameters']['through_segments']), 2)
        self.assertFalse(weak['parameters']['opposed_ends'])
        self.assertIn('wall_cut_unverified', weak['uncertainties'])

    def test_three_runs_link_two_gaps_without_multiplying_shared_wall(self):
        for a, b in [(-2400, 0), (900, 3500), (5500, 8000)]:
            self.m.add_lwpolyline([(a, -80), (b, -80), (b, 80), (a, 80)], close=True)
        self.m.add_arc((0, 0), 900, 0, 90)
        self.line((0, 0), (0, 900))
        for y in (-30, 30):
            self.line((3500, y), (5500, y))
        r = self.inspect()
        self.assertEqual(r['summary']['by_kind'], dict(door_opening=1, window_band=1, wall_segment=3))
        self.assertEqual(sorted(len(w['parameters']['linked_openings'])
                                for w in kind(r, 'wall_segment')), [1, 1, 2])

    def test_two_single_leaves_with_an_actual_intermediate_pier(self):
        for a, b in [(-2000, 0), (900, 1200), (2100, 4200)]:
            self.m.add_lwpolyline([(a, -100), (b, -100), (b, 100), (a, 100)], close=True)
        self.m.add_arc((0, 0), 900, 0, 90)
        self.m.add_arc((2100, 0), 900, 90, 180)
        self.line((0, 0), (0, 900))
        self.line((2100, 900), (2100, 0))
        r = self.inspect()
        self.assertEqual(r['summary']['single_doors'], 2)
        self.assertEqual(r['summary']['double_doors'], 0)
        walls = kind(r, 'wall_segment')
        self.assertEqual(len(walls), 3)
        pier = next(w for w in walls if len(w['parameters']['linked_openings']) == 2)
        self.assertEqual(pier['parameters']['length_mm'], 300.)

    def test_offset_corners_measure_only_the_common_material_span(self):
        self.line((-200, 0), (5200, 0))
        self.line((5000, 200), (0, 200))
        r = self.inspect()
        wall = kind(r, 'wall_segment')[0]
        self.assertEqual(wall['confidence'], 'low')
        self.assertEqual(wall['parameters']['length_mm'], 5000.)
        self.assertEqual(wall['parameters']['depth_mm'], 200.)
        self.assertFalse(wall['parameters']['linked_openings'])

    def test_unscaled_unit_override_and_elevated_plane(self):
        self.doc.units = 0
        for y in (-50, 50):
            self.line((-1200, y, 10), (0, y, 10))
            self.line((450, y, 10), (1200, y, 10))
        self.m.add_arc((0, 0, 10), 450, 0, 90)
        self.line((0, 0, 10), (0, 450, 10))
        wall = kind(self.inspect(mm_per_unit=2.), 'door_opening')[0]['parameters']
        self.assertEqual(wall['z_mm'], 20.)
        self.assertEqual(wall['measured_span_mm'], 900.)
        self.assertEqual(wall['wall_depth_mm'], 200.)

    def test_closed_radius_only_must_disclose_missing_pose(self):
        self.walls()
        self.m.add_arc((0, 0), 900, 0, 90)
        self.line((0, 0), (900, 0))
        row = kind(self.inspect(), 'door_opening')[0]
        self.assertIn('open_edge_inferred', row['uncertainties'])
        self.assertFalse(row['parameters']['leaves'][0]['open_edges'])
        self.assertEqual(row['confidence'], 'medium')
