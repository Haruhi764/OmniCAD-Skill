"""Public API checks on authored DXF streams, reopened through ezdxf."""
import io
import json
import math
import unittest

import ezdxf

from saturncad.topology import inspect_topology


def reopened(doc):
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return ezdxf.read(stream)


def rows(report, code):
    return [item for item in report['findings'] if item['code'] == code]


class TopologyTests(unittest.TestCase):
    def setUp(self):
        self.doc = ezdxf.new('R2013', units=4)
        self.m = self.doc.modelspace()

    def inspect(self, **options):
        result = inspect_topology(reopened(self.doc), **options)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertEqual(result['counts']['findings'], sum(result['by_code'].values()))
        self.assertEqual(result['counts']['findings'], sum(result['by_severity'].values()))
        self.assertEqual(result['complete'], not result['coverage']['reasons'])
        return result

    def test_read_only_stable_refs_and_no_crossing_assumption(self):
        self.m.add_line((-2, -2), (2, 2))
        self.m.add_line((-2, 2), (2, -2))
        self.m.add_text('ignored')
        self.doc.layout().add_line((0, 0), (0, 0))
        doc = reopened(self.doc)
        before = [e.dxfattribs() for e in doc.modelspace()]
        result = inspect_topology(doc)
        self.assertEqual(result, inspect_topology(doc))
        self.assertEqual(before, [e.dxfattribs() for e in doc.modelspace()])
        self.assertEqual(result['schema'], 'saturncad.topology.v1')
        self.assertEqual(result['status'], 'no_findings')
        self.assertEqual(result['counts']['open_paths'], 2)
        self.assertEqual(result['coverage']['ignored_types'], {'TEXT': 1})
        self.assertNotIn('passed', result)

    def test_scope_by_layer_handle_and_elevation(self):
        a = self.m.add_line((0, 0), (1, 0), dxfattribs={'layer': 'Frame'})
        b = self.m.add_line((1, 0), (0, 0), dxfattribs={'layer': 'FRAME'})
        self.m.add_line((0, 0), (1, 0), dxfattribs={'layer': 'Other'})
        self.m.add_line((1.001, 0), (2, 0), dxfattribs={'layer': 'Other'})
        self.m.add_line((1.002, 0, 1), (2, 0, 1), dxfattribs={'layer': 'Frame'})
        self.m.add_line((0, 0, 2), (1, 0, 2), dxfattribs={'layer': 'Frame'})
        r = self.inspect(layers='frame')
        self.assertEqual(r['by_code'], {'duplicate': 1})
        self.assertEqual([ref['handle'] for ref in r['findings'][0]['refs']],
                         [a.dxf.handle, b.dxf.handle])
        r = self.inspect(layers=['Frame'], handles=a.dxf.handle.lower())
        self.assertEqual(r['counts']['selected'], 1)
        self.assertFalse(r['findings'])
        for opts in (dict(layers=[]), dict(handles=['FFFF']), dict(layers=['Frame', 'Missing']),
                     dict(boundary_layers=['Missing'])):
            self.assertIn('unmatched_scope', self.inspect(**opts)['by_code'])

    def test_unitless_is_not_mm(self):
        self.doc.units = 0
        self.m.add_line((0, 0), (1, 0))
        self.m.add_line((1.00025, 0), (2, 0))
        r = self.inspect()
        self.assertEqual(r['status'], 'incomplete')
        self.assertIsNone(r['tolerance_model'])
        self.assertIn('unknown_units', r['by_code'])
        r = self.inspect(model_units='in')
        self.assertEqual(r['units'], dict(insunits=0, source='override',
                                          model_units='in', mm_per_unit=25.4))
        self.assertAlmostEqual(rows(r, 'micro_gap')[0]['distance_mm'], .00635)
        self.assertEqual(self.inspect(mm_per_unit=100.)['status'], 'no_findings')

    def test_dxf_layer_key_and_legacy_vertex_z(self):
        self.m.add_line((0, 0), (2, 0), dxfattribs={'layer': 'SS'})
        self.m.add_line((0, 0), (2, 0), dxfattribs={'layer': 'ß'})
        self.assertEqual(self.inspect(layers='SS')['counts']['selected'], 1)
        self.m.add_polyline2d([(0, 0, 1), (2, 0, 1)])
        self.m.add_polyline2d([(0, 0, 1), (2, 0, 2)])
        self.m.add_polyline2d([(0, 0, 1), (2, 0, 2)], dxfattribs={'elevation': (0, 0, 4)})
        self.m.add_line((0, 0, 4), (2, 0, 4))
        r = self.inspect()
        self.assertEqual(r['by_code']['non_planar'], 1)
        self.assertEqual(r['by_code']['duplicate'], 1)
        self.assertEqual([ref['z'] for ref in rows(r, 'duplicate')[0]['refs']], [4, 4])

    def test_bad_arguments(self):
        for options in (dict(tolerance_mm=float('nan')), dict(tolerance_mm=True),
                        dict(tolerance_mm=0), dict(mm_per_unit=float('inf')),
                        dict(model_units='mm', mm_per_unit=1), dict(model_units='junk'),
                        dict(max_findings=False), dict(max_candidates=-5),
                        dict(layers=['']), dict(handles=[123])):
            with self.subTest(options=options), self.assertRaises(ValueError):
                inspect_topology(self.doc, **options)

    def test_exact_zero_small_and_invalid_are_distinct(self):
        self.m.add_line((0, 0), (0, 0))
        self.m.add_line((1, 0), (1.001, 0))
        self.m.add_circle((2, 0), .004)
        self.m.add_circle((3, 0), -2)
        self.m.add_arc((4, 0), 1, 15, 15)
        self.m.add_arc((6, 0), 1, 0, 360)
        self.m.add_circle((6, 0), 1)
        self.m.add_lwpolyline([(10, 0), (11, 0), (11, 1), (10, 0)], close=True)
        self.m.add_line((float('nan'), 0), (0, 0))
        r = self.inspect()
        self.assertEqual(r['by_code']['zero_length'], 2)
        self.assertEqual(rows(r, 'zero_length')[1]['refs'][0]['segment'], 3)
        for name in ('non_finite', 'invalid_radius', 'zero_sweep'):
            self.assertEqual(rows(r, name)[0]['severity'], 'error')
        for name in ('duplicate', 'small_radius', 'short_edge'):
            self.assertEqual(rows(r, name)[0]['severity'], 'review')
        self.assertNotIn('micro_gap', r['by_code'])

    def test_reversed_cyclic_polygon_with_bulge_and_native_arc(self):
        self.m.add_lwpolyline([(0, 0, 1), (4, 0, 0), (4, 3, 0), (0, 3, 0)],
                              format='xyb', close=True)
        self.m.add_polyline2d([(4, 3, 0), (4, 0, -1), (0, 0, 0), (0, 3, 0)],
                              format='xyb', close=True)
        self.m.add_lwpolyline([(0, 0), (4, 0), (4, 3), (0, 3)], close=True)
        self.m.add_arc((20, 0), 8, -30, 90)
        self.m.add_arc((20, 0), 8, 330, 450)
        self.m.add_arc((20, 0), 8, 90, 330)
        r = self.inspect()
        self.assertEqual(r['by_code'], {'duplicate': 2})

    def test_similar_but_distinct_does_not_duplicate(self):
        self.m.add_line((0, 0), (10, 0))
        self.m.add_line((10, .005), (0, .005))
        self.m.add_arc((30, 0), 4, 0, 180)
        self.m.add_arc((30, 0), 4, 180, 360)
        r = self.inspect()
        self.assertNotIn('duplicate', r['by_code'])
        self.assertNotIn('error', r['by_severity'])

    def test_open_ends_only_and_matched_junctions(self):
        self.m.add_line((0, 0), (1, 0))
        self.m.add_line((1, 0), (1, 2))
        self.m.add_line((1.002, 0), (2, 0))
        self.m.add_lwpolyline([(10, 0), (11, 0), (11, 1), (10, .005)])
        self.m.add_lwpolyline([(20, 0), (21, 0), (21, 1), (20, 0)])
        self.m.add_arc((30, 0), 1, 0, 359.75)
        r = self.inspect()
        self.assertEqual(r['by_code'], {'micro_gap': 2, 'closure_flag': 1})
        self.assertTrue(all(row['confidence'] == 'inferred' for row in rows(r, 'micro_gap')))
        self.assertNotIn('error', r['by_severity'])

    def test_signed_ocs_and_unprojected_geometry(self):
        minus = {'extrusion': (0, 0, -1)}
        self.m.add_arc((10, 0, 2), 2, 0, 180, dxfattribs=minus)
        self.m.add_arc((-10, 0, -2), 2, 0, 180)
        self.m.add_lwpolyline([(0, 0, 1), (2, 0, 0)], format='xyb', dxfattribs=minus)
        self.m.add_lwpolyline([(0, 0, -1), (-2, 0, 0)], format='xyb')
        r = self.inspect()
        self.assertEqual(r['by_code'], {'duplicate': 2})
        self.m.add_line((0, 0, 1), (2, 0, 2), dxfattribs={'layer': '3D'})
        self.m.add_circle((1, 1), 1, dxfattribs={'extrusion': (0, 1, 1), 'layer': '3D'})
        self.m.add_polyline3d([(0, 0, 0), (1, 0, 1)], dxfattribs={'layer': '3D'})
        r = self.inspect(layers='3D')
        self.assertFalse(r['complete'])
        self.assertEqual(r['by_code'], {'non_planar': 2, 'unsupported_polyline': 1})
        self.assertNotIn('error', r['by_severity'])

    def test_boundary_network_is_opt_in(self):
        for p, q in [((0, 0), (2, 0)), ((2, 0), (2, 2)), ((0, 2), (2, 2)),
                     ((0, 2), (0, .005))]:
            self.m.add_line(p, q)
        self.assertEqual(self.inspect()['by_code'], {'micro_gap': 1})
        r = self.inspect(boundary_layers='0')
        self.assertEqual(r['by_code'], {'micro_gap': 1, 'open_boundary': 2})
        self.m[-1].dxf.end = (0, 0)
        self.assertEqual(self.inspect(boundary_layers=['0'])['status'], 'no_findings')
        self.m.add_line((0, 0), (2, 2))
        self.assertEqual(self.inspect(boundary_layers=['0'])['by_code'], {'boundary_branch': 2})

    def test_hatch_does_not_compete_with_its_sources(self):
        outline = [(0, 0), (6, 0), (6, 3), (0, 3)]
        self.m.add_lwpolyline(outline, close=True)
        h = self.m.add_hatch()
        h.paths.add_polyline_path(outline)
        h.paths.add_polyline_path([(1, 1), (2, 1), (2, 2), (1, 2)])
        self.assertEqual(self.inspect(boundary_layers='0')['status'], 'no_findings')
        h.paths.add_polyline_path([(4, 1), (8, 1), (8, 2), (4, 2)])
        r = self.inspect()
        self.assertEqual(r['by_code'], {'boundary_intersection': 2})
        self.assertEqual({ref['loop'] for ref in r['findings'][0]['refs']}, {0, 2})

    def test_hatch_cw_edge_sequence_and_gaps(self):
        h = self.m.add_hatch()
        ring = h.paths.add_edge_path()
        ring.add_arc((0, 0), 2, 0, 180, ccw=False)
        ring.add_line((2, 0), (-2, 0))
        self.assertEqual(self.inspect()['status'], 'no_findings')
        gap = h.paths.add_edge_path()
        gap.add_line((10, 0), (12, 0))
        gap.add_line((12.005, 0), (12, 3))
        gap.add_line((12, 3), (10, 0))
        h.paths.add_polyline_path([(20, 0), (22, 0), (22, 1)], is_closed=False)
        r = self.inspect()
        self.assertEqual(r['by_code'], {'boundary_gap': 2})
        self.assertEqual([row['within_tolerance'] for row in r['findings']], [True, False])
        self.assertAlmostEqual(r['findings'][0]['distance_mm'], .005)

    def test_contact_classes_and_backtracking(self):
        self.m.add_lwpolyline([(0, 0), (2, 2), (0, 2), (2, 0)], close=True)
        self.m.add_lwpolyline([(10, 0), (14, 0), (12, 0)])
        self.m.add_lwpolyline([(20, 0), (24, 0), (22, 2), (22, 0)])
        r = self.inspect()
        for code in ('self_intersection', 'self_overlap', 'self_touch', 'near_zero_signed_area'):
            self.assertEqual(r['by_code'][code], 1)
        self.assertEqual(rows(r, 'self_intersection')[0]['at'], [1., 1., 0.])
        self.assertNotIn('error', r['by_severity'])
        r = self.inspect(boundary_layers='0')
        self.assertEqual(rows(r, 'self_intersection')[0]['severity'], 'error')

    def test_arc_bulge_major_minor_chord_and_adjacent_second_hit(self):
        def curve(points, layer):
            self.m.add_lwpolyline(points, format='xyb', dxfattribs={'layer': layer})

        curve([(0, 0, 1), (4, 0, 0), (2, 1, 0), (2, -3, 0)], 'hit')
        curve([(0, 0, -1), (4, 0, 0), (2, 1, 0), (2, -3, 0)], 'miss')
        # Center (2, -1.5), radius 2.5. Both roots are outside the chord's X range.
        curve([(0, 0, 2), (4, 0, 0), (4.4, 1, 0), (4.4, -3, 0)], 'major')
        curve([(0, 0, 1), (4, 0, 0), (1, 0, 1), (5, 0, 0)], 'arc_arc')
        curve([(0, 0, 1), (4, 0, 0), (1, -3, 0)], 'adjacent')
        r = self.inspect()
        hits = {item['refs'][0]['layer']: item['at'] for item in rows(r, 'self_intersection')}
        self.assertEqual(set(hits), {'hit', 'major', 'arc_arc', 'adjacent'})
        self.assertEqual(hits['hit'], [2., -2., 0.])
        self.assertAlmostEqual(hits['major'][0], 4.4)
        self.assertEqual(sorted(round(row['at'][1], 6) for row in rows(r, 'self_intersection')
                                if row['refs'][0]['layer'] == 'major'), [-2.2, -.8])
        self.assertAlmostEqual(hits['arc_arc'][1], -math.sqrt(3.75))
        self.assertAlmostEqual(hits['adjacent'][0], 2.)

    def test_two_arc_loop_and_overlap(self):
        self.m.add_lwpolyline([(0, 0, 1), (4, 0, 1)], format='xyb', close=True)
        self.assertEqual(self.inspect()['status'], 'no_findings')
        self.m.add_lwpolyline([(0, 0, 1), (4, 0, -1)], format='xyb', close=True)
        self.assertEqual(self.inspect()['by_code'], {'self_overlap': 1, 'near_zero_signed_area': 1})

    def test_arc_contacts_are_clipped_and_tangency_is_review(self):
        self.m.add_circle((0, 0), 1)
        self.m.add_circle((2, 0), 1)
        self.m.add_line((-2, 1), (3, 1))
        self.m.add_arc((0, 0), 1, 210, 330)
        r = self.inspect(boundary_layers='0')
        self.assertEqual(r['by_code']['boundary_touch'], 3)
        self.assertEqual(r['by_code']['boundary_overlap'], 1)
        self.assertNotIn('boundary_intersection', r['by_code'])
        self.assertTrue(all(x['severity'] == 'review' for x in rows(r, 'boundary_touch')))

    def test_ellipse_and_spline_error_reporting(self):
        self.m.add_ellipse((0, 0), major_axis=(4, 0), ratio=.5)
        self.m.add_line((0, -3), (0, 3))
        self.m.add_open_spline([(10, 0), (13, 3), (9, 3), (12, 0)])
        r = self.inspect(boundary_layers=['0'])
        self.assertEqual(r['counts']['approximate_paths'], 2)
        self.assertAlmostEqual(r['resolution']['max_chord_error_mm'], .01 / 8)
        self.assertEqual(r['by_code']['boundary_intersection'], 2)
        self.assertEqual(r['by_code']['self_intersection'], 1)
        for item in rows(r, 'self_intersection') + rows(r, 'boundary_intersection'):
            self.assertEqual(item['confidence'], 'inferred')
            self.assertEqual(item['severity'], 'review')
            self.assertGreater(item['chord_error_mm'], 0)

    def test_exclusions_and_resource_limits_do_not_clear_a_drawing(self):
        self.doc.blocks.new('Empty')
        self.m.add_blockref('Empty', (0, 0))
        self.m.add_spline([(0, 0), (2, 1), (3, 4)])
        r = self.inspect()
        self.assertEqual(r['coverage']['skipped_types'], {'INSERT': 1, 'SPLINE': 1})
        self.assertFalse(r['complete'])
        for i in range(8):
            self.m.add_line((-1, -i), (1, i), dxfattribs={'layer': 'Lines'})
        for kw in ('max_entities', 'max_segments', 'max_candidates', 'max_findings'):
            r = self.inspect(layers='Lines', boundary_layers='Lines', **{kw: 2})
            self.assertEqual(r['status'], 'incomplete')
            self.assertIn(kw, r['coverage']['reasons'])
            if kw == 'max_findings':
                self.assertEqual(len(r['findings']), 2)
                self.assertEqual(r['counts']['findings_dropped'], r['counts']['findings'] - 2)

    def test_ellipse_hatch_parameter_seam_and_collapsed_spline(self):
        self.m.add_hatch().paths.add_edge_path().add_ellipse((0, 0), (2, 0), .5)
        self.assertEqual(self.inspect()['status'], 'no_findings')
        self.m.add_open_spline([(0, 0)] * 4)
        self.m.add_open_spline([(0, 0, i) for i in range(4)])
        r = self.inspect()
        self.assertEqual(r['by_code'], {'collapsed_spline': 1, 'non_planar': 1})
        self.assertEqual(rows(r, 'collapsed_spline')[0]['severity'], 'error')
