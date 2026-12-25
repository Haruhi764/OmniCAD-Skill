"""Rejection, uncertainty, read-only and resource-bound tests."""
import io
import json
import unittest
from unittest.mock import patch

import ezdxf

from saturncad.openings import infer_openings
from saturncad.openings_geometry import LIMITS


def load(doc):
    data = io.StringIO()
    doc.write(data)
    data.seek(0)
    return ezdxf.read(data)


def matching(report, name):
    return [r for r in report['features'] if r['kind'] == name]


class Counterexamples(unittest.TestCase):
    def setUp(self):
        self.d = ezdxf.new(units=4)
        self.m = self.d.modelspace()

    def report(self):
        result = infer_openings(load(self.d), tolerance_mm=.01)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        return result

    def flanks(self, z=0, other=True):
        for y in (-100, 100):
            self.m.add_line((-2400, y, z), (0, y, z))
            if other:
                self.m.add_line((900, y, z), (3000, y, z))

    def swing(self):
        self.m.add_arc((0, 0), 900, 0, 90)
        self.m.add_line((0, 0), (0, 900))

    def test_quarter_arcs_grid_and_circular_detail(self):
        for i in range(8):
            self.m.add_arc((i * 5000, 0), 900, 0, 90)
            self.m.add_circle((i * 5000, 0), 800)
        self.assertFalse(self.report()['features'])
        for i in range(17):
            self.m.add_line((i * 150, 4000), (i * 150, 6400))
            self.m.add_line((0, 4000 + i * 150), (2400, 4000 + i * 150))
        r = self.report()
        self.assertFalse(r['summary']['limits'])
        self.assertFalse(matching(r, 'door_opening'))
        self.assertFalse(matching(r, 'window_band'))
        self.assertFalse(matching(r, 'wall_segment'))

    def test_sector_does_not_make_a_door_without_flanks(self):
        self.swing()
        self.m.add_line((0, 0), (900, 0))
        r = self.report()
        self.assertFalse(matching(r, 'door_opening'))
        weak = matching(r, 'swing_candidate')[0]
        self.assertIn('pose_assignment_tentative', weak['uncertainties'])
        self.assertEqual(weak['confidence'], 'low')
        self.flanks(other=False)
        r = self.report()
        self.assertFalse(matching(r, 'door_opening'))
        self.assertIn('only_partial_or_misaligned_wall_ends',
                      matching(r, 'swing_candidate')[0]['uncertainties'])

    def test_facing_quarter_arcs_without_radius_strokes(self):
        self.flanks()
        self.m.add_arc((0, 0), 450, 0, 90)
        self.m.add_arc((900, 0), 450, 90, 180)
        r = self.report()
        self.assertEqual(r['summary']['door_leaves'], 0)
        self.assertEqual(r['summary']['double_doors'], 0)
        self.assertEqual(len(matching(r, 'wall_gap')), 1)
        weak = matching(r, 'swing_candidate')[0]
        self.assertEqual(weak['parameters']['leaf_count'], 2)
        self.assertIn('opening_not_established', weak['uncertainties'])

    def test_one_missing_radius_of_double_is_retained_for_review(self):
        self.flanks()
        self.m.add_arc((0, 0), 450, 0, 90)
        self.m.add_line((0, 0), (0, 450))
        self.m.add_arc((900, 0), 450, 90, 180)
        r = self.report()
        self.assertEqual(r['summary']['double_doors'], 0)
        self.assertFalse(matching(r, 'door_opening'))
        weak = matching(r, 'swing_candidate')[0]
        self.assertEqual(weak['parameters']['leaf_count'], 2)
        self.assertEqual(weak['confidence'], 'low')

    def test_real_gap_and_arc_alone_do_not_confirm_leaf(self):
        self.flanks()
        self.m.add_arc((0, 0), 900, 0, 90)
        r = self.report()
        self.assertFalse(matching(r, 'door_opening'))
        self.assertIn('open_edge_inferred', matching(r, 'swing_candidate')[0]['uncertainties'])

    def test_long_short_skew_and_offset_lines_are_not_radial(self):
        self.flanks()
        self.m.add_arc((0, 0), 900, 0, 90)
        self.m.add_line((0, -500), (0, 1300))
        self.m.add_line((0, 0), (0, 400))
        self.m.add_line((0, 0), (10, 900))
        self.m.add_line((20, 0), (20, 900))
        self.m.add_line((-20, 0), (-20, 900))
        r = self.report()
        self.assertFalse(matching(r, 'door_opening'))
        self.assertFalse(matching(r, 'swing_candidate')[0]['parameters']['leaves'][0]['open_edges'])

    def test_separate_elevations_never_supply_opposite_wall(self):
        self.swing()
        self.flanks(z=3)
        self.m.add_line((-2000, 0, 1), (0, 0, 2))
        self.m.add_arc((0, 0), 900, 0, 90, dxfattribs={'extrusion': (0, 1, 1)})
        r = self.report()
        self.assertEqual(r['summary']['planes'], 2)
        self.assertEqual(r['summary']['ignored']['non_planar'], 2)
        self.assertFalse(matching(r, 'door_opening'))

    def test_through_strokes_override_overdrawn_endpoints(self):
        self.flanks()
        self.swing()
        for y in (-100, 100):
            self.m.add_line((-3400, y), (3700, y))
        r = self.report()
        self.assertEqual(r['summary']['door_leaves'], 0)
        weak = matching(r, 'swing_candidate')[0]
        self.assertIn('unbroken_stroke_across_span', weak['uncertainties'])
        self.assertEqual(len(weak['parameters']['through_segments']), 2)

    def test_duplicate_swing_evidence_does_not_multiply_claims(self):
        self.flanks()
        self.swing()
        self.swing()
        r = self.report()
        self.assertEqual(r['summary']['single_doors'], 1)
        self.assertEqual(len(matching(r, 'swing_candidate')), 1)
        self.assertIn('opening_already_claimed', matching(r, 'swing_candidate')[0]['uncertainties'])

    def test_double_radial_motifs_on_unrelated_hinges(self):
        self.swing()
        self.m.add_arc((1850, 200), 900, 90, 180)
        self.m.add_line((1850, 200), (1850, 1100))
        r = self.report()
        self.assertEqual(r['summary']['double_doors'], 0)
        self.assertFalse(matching(r, 'door_opening'))

    def test_isolated_rails_and_furniture_rectangle_do_not_prove_infill(self):
        self.m.add_lwpolyline([(0, 0), (2400, 0), (2400, 500), (0, 500)], close=True)
        for y in (50, 110, 200):
            self.m.add_line((0, y), (2400, y))
        r = self.report()
        self.assertFalse(matching(r, 'window_band'))
        self.assertFalse(matching(r, 'door_opening'))
        self.assertTrue(all(row['confidence'] == 'low' for row in r['features']))

    def test_metadata_independence_and_read_only(self):
        self.flanks()
        self.swing()
        before = self.report()
        self.d.appids.add('BLIND_TEST')
        for i, entity in enumerate(self.m):
            entity.dxf.layer = ('X', 'GARBAGE', 'not-a-wall', '标签')[i % 4]
            entity.set_xdata('BLIND_TEST', [(1000, 'ignored business hint'), (1070, i)])
        doc = load(self.d)
        saved = [(e.dxfattribs(), list(e.get_xdata('BLIND_TEST'))) for e in doc.modelspace()]
        result = infer_openings(doc, tolerance_mm=.01)
        self.assertEqual(before, result)
        self.assertEqual(result, infer_openings(doc, tolerance_mm=.01))
        self.assertEqual(saved, [(e.dxfattribs(), list(e.get_xdata('BLIND_TEST')))
                                 for e in doc.modelspace()])

    def test_insert_and_paperspace_do_not_supply_evidence(self):
        self.swing()
        block = self.d.blocks.new('IGNORE')
        for target in [block, self.d.layout()]:
            for y in (-100, 100):
                target.add_line((-1700, y), (0, y))
                target.add_line((900, y), (2400, y))
        self.m.add_blockref('IGNORE', (0, 0))
        self.m.add_text('window door wall 900', dxfattribs={'height': 150})
        r = self.report()
        self.assertFalse(matching(r, 'door_opening'))
        self.assertEqual(r['summary']['ignored'], {'INSERT': 1, 'TEXT': 1})

    def test_invalid_arguments_and_declared_unitless(self):
        self.d.units = 0
        self.flanks()
        self.swing()
        doc = load(self.d)
        with self.assertRaises(ValueError):
            infer_openings(doc, tolerance_mm=.01)
        for bad in [False, '0.1', -1., 0., float('inf'), float('nan')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                infer_openings(doc, tolerance_mm=bad, mm_per_unit=1)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                infer_openings(doc, tolerance_mm=.01, mm_per_unit=bad)
        r = infer_openings(doc, tolerance_mm=.01, mm_per_unit=1)
        self.assertEqual(r['units']['source'], 'override')
        self.assertEqual(r['summary']['single_doors'], 1)

    def test_extreme_coordinates_and_nonfinite_values(self):
        self.m.add_line((1e16, 0), (1e16 + 50, 0))
        self.m.add_line((0, 0), (float('nan'), 1))
        self.swing()
        self.flanks()
        r = self.report()
        self.assertEqual(r['summary']['limits']['resolution'], 1)
        self.assertEqual(r['summary']['ignored']['non_finite'], 1)
        self.assertTrue(r['impact']['search_limited'])
        self.assertIn('partial_search', r['limitations'])

    def test_each_budget_is_visible(self):
        self.flanks()
        self.swing()
        for name in ('segments', 'entities', 'local_probes', 'probes', 'features'):
            with self.subTest(name=name), patch.dict(LIMITS, {name: 1}):
                r = self.report()
                self.assertIn(name, r['summary']['limits'])
                self.assertTrue(r['impact']['search_limited'])
                self.assertIn('partial_search', r['limitations'])
                if name == 'features':
                    self.assertEqual(len(r['features']), 1)

    def test_short_chain_limit_and_dense_local_query(self):
        for i in range(170):
            self.m.add_line((i * 100, 0), ((i + 1) * 100, 0))
        self.assertIn('chain_parts', self.report()['summary']['limits'])
        self.swing()
        for i in range(810):
            self.m.add_line((0, i * .01), (780, i * .01))
        r = self.report()
        self.assertIn('local_probes', r['summary']['limits'])
        self.assertFalse(matching(r, 'door_opening'))

    def test_two_short_axis_ticks_and_an_arc_are_insufficient(self):
        self.swing()
        self.m.add_line((-80, 0), (0, 0))
        self.m.add_line((900, 0), (980, 0))
        r = self.report()
        self.assertFalse(matching(r, 'door_opening'))
        self.assertTrue(matching(r, 'swing_candidate'))

    def test_nearly_coincident_strokes_do_not_make_a_window(self):
        self.flanks()
        for y in (10., 10., 10.1):
            self.m.add_line((0, y), (900, y))
        r = self.report()
        self.assertFalse(matching(r, 'window_band'))
        self.assertEqual(len(matching(r, 'wall_gap')), 1)

    def test_truncated_results_do_not_retain_high_confidence(self):
        self.flanks()
        self.swing()
        with patch.dict(LIMITS, {'features': 1}):
            r = self.report()
        self.assertEqual(r['summary']['limits'], {'features': 1})
        self.assertNotIn('high', r['summary']['by_confidence'])
        self.assertIn('partial_search', r['features'][0]['uncertainties'])

    def test_no_fictitious_gap_over_skipped_chain(self):
        for y in (-100, 100):
            self.m.add_line((-3000, y), (0, y))
            for i in range(140):
                self.m.add_line((300 + i * 10, y), (310 + i * 10, y))
            self.m.add_line((2000, y), (4200, y))
        r = self.report()
        self.assertIn('chain_parts', r['summary']['limits'])
        self.assertFalse(matching(r, 'window_band'))
        self.assertFalse(matching(r, 'wall_gap'))
