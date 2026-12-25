"""Synthetic DXF round trips only. No installed CAD application required."""
import json
import math
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

import ezdxf
from ezdxf.math import Vec2

from saturncad import dxf, intent, mechanical, records
from saturncad.semantics import impact_for, infer_features


ROOT = Path(__file__).resolve().parents[1]


def new():
    return ezdxf.new("R2018", units=4)


def ring(m, count=6, pitch=40, radius=2, center=(0, 0), angle=0, layer="0"):
    return [m.add_circle(Vec2(center) + Vec2.from_angle(angle + math.tau * i / count, pitch),
                         radius, dxfattribs={"layer": layer}) for i in range(count)]


def handles(entities):
    return sorted(e.dxf.handle for e in entities)


class Readback(unittest.TestCase):
    def setUp(self):
        evidence = ROOT / ".local" / "evidence" / "semantics"
        evidence.mkdir(exist_ok=True, parents=True)
        tmp = TemporaryDirectory(dir=evidence)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.dxf"

    def reopen(self, doc):
        doc.saveas(self.path)
        return ezdxf.readfile(self.path)

    def infer(self, doc, **options):
        report = infer_features(self.reopen(doc), **options)
        self.assertTrue(report["requires_review"])
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        self.assertEqual(len({f["id"] for f in report["features"]}), len(report["features"]))
        return report


class InheritedExamples(Readback):
    def sample(self, name):
        recipe = json.loads((ROOT / "examples" / (name + ".json")).read_text(encoding="utf8"))
        job = mechanical.compile_recipe(recipe)
        doc = self.reopen(dxf.build(job))
        self.assertTrue(records.clean(dxf.audit(doc, job)))
        return doc

    def test_flange_without_manifest_or_xdata_is_read_only(self):
        doc = self.sample("flange-b")
        tagged = dxf.indexed(doc.modelspace())
        bolts = [tagged["bolt-" + str(i)] for i in range(1, 7)]
        expected = handles(bolts)
        pitch = tagged["plan-pitch"].dxf.handle
        for e in doc.modelspace():
            e.discard_xdata(dxf.APPID)
        doc = self.reopen(doc)
        before = intent.snapshot(doc)
        report = infer_features(doc, changed_handles=expected[0])
        self.assertEqual(before, intent.snapshot(doc))
        self.assertEqual(report, infer_features(doc, changed_handles=[expected[0]]))
        self.assertEqual(report["summary"]["circles"], 10)
        self.assertEqual(report["summary"]["pattern_circles"], 6)
        self.assertEqual(report["summary"]["dimensions"], 6)
        feature, = report["features"]
        self.assertEqual(feature["kind"], "hole_ring")
        self.assertEqual(feature["members"], expected)
        self.assertEqual(feature["support"], [pitch])
        self.assertEqual(feature["confidence"], "high")
        self.assertAlmostEqual(feature["parameters"]["pitch_diameter_mm"], 120)
        self.assertAlmostEqual(feature["parameters"]["radius_mm"], 6)
        self.assertEqual(report["impact"]["feature_ids"], [feature["id"]])
        self.assertEqual(impact_for(report, pitch)["peer_handles"], expected)
        self.assertFalse(any(d["association_verified"] for d in report["dependencies"]))

    def test_shaft_readbacks_do_not_turn_round_profiles_into_holes(self):
        for name in ("shaft-a", "shaft-c"):
            with self.subTest(example=name):
                doc = self.sample(name)
                summary = infer_features(doc)["summary"]
                self.assertGreater(summary["dimensions"], 0)
                self.assertEqual(summary["pattern_circles"], 0)


class CircleEvidence(Readback):
    def test_random_isolated_concentric_and_symbol_circles(self):
        doc = new()
        m = doc.modelspace()
        m.add_circle((120, -35), 6)
        for radius in (2, 4, 20, 40):
            m.add_circle((0, 0), radius)
        for layer in ("S-SYMBOLS", "DIM", "注释符号", "AXIS"):
            ring(m, layer=layer)
        for x, y in [(9, 4), (-6, -4), (2, 9), (6, 33), (37, 17), (0, -8)]:
            m.add_circle((x, y), 1, dxfattribs={"layer": "HOLES"})
        m.add_text("12×Ø2 PCD 80 HOLES")
        self.assertFalse(self.infer(doc)["features"])

    def test_distorted_duplicate_overlapping_and_incomplete_patterns(self):
        for case in ("missing", "drift", "unequal", "duplicate", "overlap", "irregular", "arc"):
            with self.subTest(case=case):
                doc = new()
                m = doc.modelspace()
                seq = ring(m, count=8, radius=16 if case == "overlap" else 2)
                if case == "missing":
                    m.delete_entity(seq[3])
                if case == "drift":
                    seq[0].dxf.center = (40.08, 0)
                if case == "unequal":
                    seq[0].dxf.radius = 2.04
                if case == "duplicate":
                    m.add_circle(seq[0].dxf.center, 2)
                if case == "irregular":
                    seq[1].dxf.center = Vec2.from_deg_angle(42, 40)
                if case == "arc":
                    p = seq[5].dxf.center
                    m.delete_entity(seq[5])
                    m.add_arc(p, 2, 0, 350)
                self.assertFalse(self.infer(doc)["features"])

    def test_same_radius_in_two_views_and_concentric_rings(self):
        doc = new()
        m = doc.modelspace()
        groups = [ring(m, count=8, pitch=35), ring(m, count=6, pitch=70, angle=.22),
                  ring(m, count=5, pitch=29, center=(600, 25))]
        features = self.infer(doc)["features"]
        self.assertCountEqual([f["members"] for f in features], list(map(handles, groups)))
        self.assertTrue(all(f["confidence"] == "low" for f in features))

    def test_repeated_views_same_radius_inner_noise_and_a_separate_row(self):
        doc = new()
        m = doc.modelspace()
        groups = [ring(m, pitch=30, radius=1, center=(x, 0)) for x in (0, 200, 400)]
        for p in ((0, 0), (204, 7), (414, 6)):
            m.add_circle(p, 1)
        groups.append([m.add_circle((500 + i * 12, 5), 1) for i in range(4)])
        report = self.infer(doc)
        self.assertEqual(report["summary"]["by_kind"], {"hole_ring": 3, "hole_array": 1})
        self.assertCountEqual([f["members"] for f in report["features"]], list(map(handles, groups)))

    def test_missing_centre_of_square_lattice_is_not_two_bolt_circles(self):
        doc = new()
        for x in (-10, 0, 10):
            for y in (-10, 0, 10):
                if x or y:
                    doc.modelspace().add_circle((x, y), 1)
        self.assertFalse(self.infer(doc)["features"])

    def test_pitch_support_disambiguates_a_subset_but_is_not_a_member(self):
        doc = new()
        m = doc.modelspace()
        guide = m.add_circle((1, 5), 35, dxfattribs={"linetype": "CENTER2"})
        bolts = ring(m, count=7, pitch=35, center=(1, 5), angle=.37)
        m.add_circle((10, 13), 2)
        f, = self.infer(doc)["features"]
        self.assertEqual(f["members"], handles(bolts))
        self.assertEqual(f["support"], handles([guide]))
        self.assertIn("matching_pitch_guide", f["evidence"])
        self.assertIn("hole_function_unverified", f["uncertainties"])

    def test_square_ambiguity_and_unmarked_triangle(self):
        doc = new()
        ring(doc.modelspace(), count=4)
        ring(doc.modelspace(), count=3, radius=4)
        f, = self.infer(doc)["features"]
        self.assertIn("also_square_array", f["uncertainties"])
        self.assertEqual(f["confidence"], "low")

    def test_units_rotation_reflection_permutation_and_small_noise(self):
        for units, scale, angle, reflect in [(4, 1, 0, 1), (1, 25.4, -.63, -1), (6, 1000, 1.8, 1)]:
            with self.subTest(units=units):
                doc = new()
                doc.units = units
                m = doc.modelspace()
                points = [(i * 20, j * 13) for i in range(6) for j in range(4)]
                rng = random.Random(17278)
                rng.shuffle(points)
                for x, y in points:
                    p = Vec2(x * reflect + rng.uniform(-.001, .001), y).rotate(angle)
                    m.add_circle((p + Vec2(-736, 41)) / scale, 2 / scale,
                                 dxfattribs={"layer": "安装孔"})
                f, = self.infer(doc)["features"]
                self.assertEqual(f["kind"], "hole_array")
                self.assertEqual(f["confidence"], "medium")
                self.assertEqual(f["parameters"]["shape"], [6, 4])
                for actual, expected in zip(f["parameters"]["pitch_mm"], [20, 13]):
                    self.assertAlmostEqual(actual, expected, delta=.001)
                self.assertLessEqual(f["parameters"]["max_error_mm"], .01)

    def test_row_and_lattice_hole_rejection(self):
        for case in ("row", "drift", "missing", "duplicate", "sparse", "staggered"):
            with self.subTest(case=case):
                doc = new()
                for x in range(5):
                    for y in range(1 if case == "row" else 4):
                        p = Vec2(10 * x, 12 * y)
                        if x == 1 and y == 1:
                            if case == "missing":
                                continue
                            if case == "duplicate":
                                p = Vec2(0, 0)
                            if case == "drift":
                                p += Vec2(.2, 0)
                        if case == "sparse" and x != y:
                            continue
                        if case == "staggered" and y % 2:
                            p += Vec2(5, 0)
                        doc.modelspace().add_circle(p.rotate(.72), 2)
                features = self.infer(doc)["features"]
                if case in ("row", "sparse"):
                    # A single diagonal is a row, never a filled 2-D array.
                    self.assertEqual(features[0]["parameters"]["shape"], [5 if case == "row" else 4, 1])
                else:
                    self.assertFalse(features)

    def test_unitless_requires_scale_and_tolerance_is_physical(self):
        doc = new()
        doc.units = 0
        ring(doc.modelspace())[0].dxf.center = (40.002, 0)
        doc = self.reopen(doc)
        with self.assertRaisesRegex(ValueError, "mm_per_unit"):
            infer_features(doc)
        for n in (-1, 0, True, float("inf"), float("nan"), "1"):
            with self.subTest(value=n), self.assertRaises(ValueError):
                infer_features(doc, mm_per_unit=1, tolerance_mm=n)
            with self.subTest(value=n), self.assertRaises(ValueError):
                infer_features(doc, mm_per_unit=n)
        self.assertTrue(infer_features(doc, mm_per_unit=1)["features"])
        self.assertFalse(infer_features(doc, mm_per_unit=1000)["features"])


class LineEvidence(Readback):
    def test_mirror_needs_a_finite_axis_and_unique_radius_consistent_pairs(self):
        def transform(x, y):
            return Vec2(x, y).rotate(.43) + Vec2(750, 124)

        for case in ("ok", "short", "wrong_radius", "ambiguous", "no_hint", "off_axis"):
            with self.subTest(case=case):
                doc = new()
                m = doc.modelspace()
                axis = m.add_line(transform(0, -60), transform(0, 4 if case == "short" else 60),
                                  dxfattribs={"layer": "0" if case == "no_hint" else "中心线"})
                pairs = []
                for x, y, r in [(22, -8, 2), (31, 19, 5), (47, 3, 1)]:
                    left = m.add_circle(transform(-x, y), r)
                    right = m.add_circle(transform(x, y + (.05 if case == "off_axis" else 0)),
                                         r + (.03 if case == "wrong_radius" else 0))
                    pairs.append(handles([left, right]))
                if case == "ambiguous":
                    for x in (-22, 22):
                        m.add_circle(transform(x, -8), 2)
                result = self.infer(doc, changed_handles=axis.dxf.handle)
                if case == "ok":
                    feature, = result["features"]
                    self.assertEqual(feature["kind"], "mirror_symmetry")
                    self.assertEqual(feature["parameters"]["pairs"], sorted(pairs))
                    self.assertEqual(feature["support"], handles([axis]))
                    self.assertEqual(len(result["impact"]["peer_handles"]), 6)
                    self.assertEqual(result["summary"]["pattern_circles"], 0)
                else:
                    self.assertFalse(result["features"])

    def test_rotated_reversed_inherited_linetype_and_irregular_axis_spacing(self):
        doc = new()
        doc.linetypes.new("CENTER", dxfattribs={"pattern": [1, .5, -.5]})
        doc.layers.new("Construction", dxfattribs={"linetype": "CENTER"})
        m = doc.modelspace()
        attrs = {"layer": "Construction"}

        def tr(x, y):
            return Vec2(x, y).rotate_deg(-31) + Vec2(1488, -731)

        group = []
        for y in (0, 30, 77):
            group.append(m.add_line(tr(108, y), tr(-8, y), dxfattribs=attrs))
        for x in (0, 50, 100):
            group.append(m.add_lwpolyline([tr(x, -10), tr(x, 88)], dxfattribs=attrs))
        f, = self.infer(doc)["features"]
        self.assertEqual(f["kind"], "axis_grid")
        self.assertEqual(f["members"], handles(group))
        self.assertIn("axis_layer_or_linetype", f["evidence"])
        self.assertIn(None, f["parameters"]["pitch_mm"])
        self.assertNotIn("regular_spacing", f["evidence"])

    def test_unmarked_grid_requires_extensions_and_two_crossing_families(self):
        for ext, shift, expected in ((4, 0, True), (0, 0, False), (4, 100, False)):
            with self.subTest(ext=ext, shift=shift):
                doc = new()
                m = doc.modelspace()
                for k in (0, 10, 20):
                    m.add_line((-ext, k), (20 + ext, k))
                    m.add_line((k + shift, -ext), (k + shift, 20 + ext))
                result = self.infer(doc)
                self.assertEqual("axis_grid" in result["summary"]["by_kind"], expected)
                if expected:
                    self.assertEqual(result["features"][0]["confidence"], "low")
                else:
                    self.assertEqual(result["summary"]["by_kind"], {"linear_repeat": 2})

    def test_wall_context_adjacent_only_and_no_transitive_impact(self):
        doc = new()
        m = doc.modelspace()
        walls = [m.add_line((100, y), (0, y), dxfattribs={"layer": "A-WALL"})
                 for y in (5, 0, 10, 15)]
        for y in (30, 35):
            m.add_line((0, y), (100, y))
        m.add_line((90, 20), (190, 20), dxfattribs={"layer": "A-WALL"})
        m.add_line((0, 40), (100, 47), dxfattribs={"layer": "A-WALL"})
        r = self.infer(doc, changed_handles=walls[1].dxf.handle)
        self.assertEqual(r["summary"]["by_kind"], {"wall_pair": 3})
        self.assertTrue(all(f["parameters"]["gap_mm"] == 5 for f in r["features"]))
        self.assertEqual(r["impact"]["peer_handles"], handles([walls[0]]))
        self.assertEqual(len(r["impact"]["feature_ids"]), 1)

    def test_repetition_requires_equal_spacing_and_extents(self):
        for offsets, ends, count in [([0, 5, 10, 15], [50] * 4, 1),
                                     ([0, 5, 11], [50] * 3, 0),
                                     ([0, 5, 10], [50, 50, 51], 0)]:
            with self.subTest(offsets=offsets):
                doc = new()
                for y, x in zip(offsets, ends):
                    doc.modelspace().add_line((0, y), (x, y - .000001))
                result = self.infer(doc)
                self.assertEqual(result["summary"]["by_kind"].get("linear_repeat", 0), count)


class DimensionEvidence(Readback):
    def test_ambiguous_shared_vertex_segment_rim_and_unmatched(self):
        doc = new()
        m = doc.modelspace()
        path = m.add_lwpolyline([(0, 0), (5, 5), (10, 0)])
        segment = m.add_line((0, 0), (12, 0))
        circle = m.add_circle((20, 0), 3)
        distractor = m.add_line((0, 20), (12, 20))
        m.add_linear_dim((0, 20), (0, 0), (6, 0), text="999").render()
        m.add_linear_dim((0, 25), (23, 0), (45, 0)).render()
        m.add_linear_dim((0, 30), (-20, 0), (-10, 0)).render()
        first, second, third = self.infer(doc)["dependencies"]
        self.assertEqual(first["handles"], handles([path, segment]))
        self.assertNotIn(distractor.dxf.handle, first["handles"])
        w1, w2 = first["witnesses"]
        self.assertEqual((w1["status"], w2["status"]), ("ambiguous", "unique"))
        self.assertEqual(w2["matches"][0]["role"], "segment")
        self.assertEqual(first["confidence"], "low")
        self.assertEqual(second["handles"], handles([circle]))
        self.assertEqual(second["witnesses"][0]["matches"][0]["role"], "rim")
        self.assertEqual(second["witnesses"][1]["status"], "unmatched")
        self.assertEqual(third["confidence"], "none")

    def test_radius_and_diameter_joint_evidence_bounded_arc(self):
        doc = new()
        m = doc.modelspace()
        circle = m.add_circle((0, 0), 9)
        m.add_circle((0, 0), 12)
        m.add_circle((0, 3), math.hypot(9, 3))  # same chord, wrong centre
        arc = m.add_arc((30, 0), 5, 300, 25)
        m.add_diameter_dim((0, 0), radius=9, angle=0, text="Ø300").render()
        m.add_radius_dim((30, 0), radius=5, angle=340).render()
        m.add_radius_dim((30, 0), radius=5, angle=70).render()
        m.add_diameter_dim((30, 0), radius=5, angle=10).render()
        m.add_radius_dim((0, 0), radius=7, angle=30).render()
        diameter, radius, *missing = self.infer(doc)["dependencies"]
        self.assertEqual(diameter["handles"], handles([circle]))
        self.assertEqual(radius["handles"], handles([arc]))
        for dep in (diameter, radius):
            self.assertEqual(dep["confidence"], "high")
            self.assertFalse(dep["association_verified"])
        for dep in missing:
            self.assertFalse(dep["handles"])

    def test_angular_aligned_and_ordinate_exclude_annotation_locations(self):
        doc = new()
        m = doc.modelspace()
        a, b, c = (0, 0), (20, 0), (0, 20)
        m.add_line(a, b)
        m.add_line(a, c)
        m.add_angular_dim_2l((7, 7), (a, b), (a, c)).render()
        m.add_angular_dim_3p((8, 8), a, b, c).render()
        aligned = m.add_aligned_dim(b, c, 4)
        aligned.dimension.dxf.dimtype = 33
        aligned.render()
        m.add_ordinate_dim(b, (2, 7), 1, origin=a).render()
        deps = self.infer(doc)["dependencies"]
        self.assertEqual([d["kind"] for d in deps], ["angular_2l", "angular_3p", "aligned", "ordinate"])
        self.assertEqual([len(d["witnesses"]) for d in deps], [4, 3, 2, 2])
        self.assertTrue(all(w["status"] in ("unique", "ambiguous") for d in deps for w in d["witnesses"]))
        self.assertEqual([w["field"] for w in deps[-1]["witnesses"]], ["defpoint", "defpoint2"])

    def test_matching_uses_distance_across_cells_and_not_bulge_chords(self):
        doc = new()
        m = doc.modelspace()
        line = m.add_line((-.003, 0), (-12, 0))
        m.add_lwpolyline([(8, 0, 1), (18, 0, 0)], format="xyb")
        m.add_linear_dim((0, 5), (.004, 0), (13, 0)).render()
        m.add_linear_dim((0, 10), (.005, .008), (30, 0)).render()
        report = self.infer(doc)
        first, second = report["dependencies"]
        self.assertEqual(first["handles"], handles([line]))
        self.assertAlmostEqual(first["witnesses"][0]["matches"][0]["error_mm"], .007)
        self.assertEqual(first["witnesses"][1]["status"], "unmatched")
        self.assertFalse(second["handles"])
        self.assertIn("bulged_path_vertices_only", report["summary"]["limits"])

    def test_impact_before_deletion_is_bounded_and_works_after_serialization(self):
        doc = new()
        m = doc.modelspace()
        holes = ring(m)
        unrelated = m.add_line((200, 0), (220, 0))
        dims = []
        for c in (holes[0], holes[2]):
            dim = m.add_radius_dim(c.dxf.center, radius=2, angle=32)
            dim.render()
            dims.append(dim.dimension)
        outer = m.add_linear_dim((0, 40), (200, 0), (220, 0))
        outer.render()
        d = self.reopen(doc)
        changed = holes[0].dxf.handle
        report = json.loads(json.dumps(infer_features(d)))
        impact = impact_for(report, [changed.lower(), changed, "ABCDEF"])
        self.assertEqual(impact["direct_dimensions"], handles(dims[:1]))
        self.assertEqual(impact["peer_dimensions"], handles(dims[1:]))
        self.assertEqual(impact["peer_handles"], handles(holes[1:]))
        self.assertEqual(impact["unlinked_handles"], ["ABCDEF"])
        self.assertNotIn(unrelated.dxf.handle, impact["peer_handles"])
        reverse = impact_for(report, dims[0].dxf.handle)
        self.assertEqual(reverse["dimension_sources"], [changed])
        self.assertFalse(reverse["feature_ids"])
        d.modelspace().delete_entity(d.entitydb[changed])
        after = self.infer(d, changed_handles=changed)
        self.assertIn(changed, after["impact"]["unlinked_handles"])
        self.assertFalse(after["features"])
        self.assertEqual(impact_for(report, changed)["direct_dimensions"], handles(dims[:1]))


class ScopeAndScale(Readback):
    def test_seeded_transform_sweep_preserves_exact_memberships(self):
        doc = new()
        m = doc.modelspace()
        rng = random.Random(17278)
        expected = {}
        for i in range(120):
            theta = rng.uniform(-math.pi, math.pi)
            center = Vec2(rng.uniform(-1e6, 1e6), rng.uniform(-1e6, 1e6))
            if i % 2:
                n = rng.randint(5, 48)
                points = [Vec2.from_angle(math.tau * j / n + theta, 100) for j in range(n)]
            else:
                nx, ny = rng.randint(3, 25), rng.randint(1, 14)
                points = [Vec2(x * 12, y * 7).rotate(theta) for x in range(nx) for y in range(ny)]
            rng.shuffle(points)
            entities = []
            for p in points:
                noise = Vec2(rng.uniform(-.001, .001), rng.uniform(-.001, .001))
                entities.append(m.add_circle(center + p + noise, 1 + rng.uniform(-.001, .001),
                                             dxfattribs={"layer": f"T{i}"}))
            expected[tuple(handles(entities))] = "hole_ring" if i % 2 else "hole_array"
        r = self.infer(doc)
        self.assertEqual({tuple(f["members"]): f["kind"] for f in r["features"]}, expected)

    def test_no_block_recursion_paper_or_projection(self):
        doc = new()
        m = doc.modelspace()
        a, b = doc.blocks.new("first"), doc.blocks.new("second")
        a.add_blockref("second", (0, 0))
        b.add_blockref("first", (0, 0))
        ring(a)
        m.add_blockref("first", (0, 0))
        ring(doc.layout())
        for x in range(6):
            m.add_circle((x * 10, 0, 1), 2)
            m.add_circle((x * 10, 0), 2, dxfattribs={"extrusion": (0, 1, 0)})
        m.add_line((1, 1), (1, 1))
        r = self.infer(doc)
        self.assertFalse(r["features"])
        self.assertEqual(r["summary"]["model_entities"], 14)
        self.assertEqual(r["summary"]["ignored"], {"INSERT": 1, "outside_xy_plane": 6,
                                                    "unsupported_extrusion": 6, "degenerate_path": 1})

    def test_thickness_and_coordinates_too_coarse_for_tolerance_are_reported(self):
        doc = new()
        m = doc.modelspace()
        for i in range(4):
            m.add_circle((10 * i, 0), 1, dxfattribs={"thickness": 2})
            m.add_circle((1e17, 100 * i), 1)
        r = self.infer(doc)
        self.assertFalse(r["features"])
        self.assertEqual(r["summary"]["ignored"],
                         {"nonzero_thickness": 4, "nonfinite_or_insufficient_precision": 4})

    def test_many_coincident_witnesses_never_collapse_to_unique(self):
        doc = new()
        m = doc.modelspace()
        for _ in range(320):
            m.add_line((0, 0), (10, 0))
        m.add_linear_dim((0, 9), (0, 0), (10, 0)).render()
        r = self.infer(doc)
        self.assertFalse(r["features"])
        self.assertTrue(r["impact"]["search_limited"])
        self.assertEqual(r["summary"]["witnesses"], {"limited": 2})
        for w in r["dependencies"][0]["witnesses"]:
            self.assertLessEqual(len(w["matches"]), 12)

    def test_probe_budget_even_when_only_one_visible_match(self):
        doc = new()
        m = doc.modelspace()
        for radius in range(1, 350):
            m.add_circle((0, 0), radius)
        m.add_radius_dim((0, 0), radius=1, angle=90).render()
        r = self.infer(doc)
        dep, = r["dependencies"]
        self.assertEqual(len(dep["handles"]), 1)
        self.assertEqual(dep["confidence"], "low")
        self.assertEqual(r["summary"]["witnesses"], {"limited": 2})

    def test_large_compact_grid_and_rotated_array(self):
        doc = new()
        m = doc.modelspace()
        for i in range(1024):
            m.add_line((-8, i), (1040, i), dxfattribs={"layer": "轴网"})
            m.add_line((i, -8), (i, 1040), dxfattribs={"layer": "轴网"})
        for i in range(64):
            for j in range(64):
                m.add_circle(Vec2(i * 15, j * 10).rotate(.37) + Vec2(3020, -788), 1)
        r = self.infer(doc)
        self.assertEqual(r["summary"]["by_kind"], {"axis_grid": 1, "hole_array": 1})
        self.assertEqual(r["summary"]["pattern_circles"], 4096)
        self.assertEqual(r["summary"]["model_entities"], 6144)
        self.assertLess(len(json.dumps(r["summary"])), 512)
        self.assertLess(len(json.dumps(r)), 100000)
        self.assertEqual(sum(len(f["members"]) for f in r["features"]), 6144)
        self.assertFalse(r["summary"]["limits"])
