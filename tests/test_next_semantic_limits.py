"""DXF readback tests for two separated rectangular populations. No fixture archive needed."""
import json
import math
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

import ezdxf
from ezdxf.math import Vec2

from saturncad import dxf, records
from saturncad.inspection import inspect_drawing
from saturncad.semantics import impact_for, infer_features


ROOT = Path(__file__).resolve().parents[1] / ".local/evidence/semantic-limits"


def panels(doc, *, widths=(5, 5), rows=6, gap=26.375, dx=12, dy=16, radius=3,
           angle=0, offset=(0, 0), scale=1, reflect=1, layer="HOLE", noise=0,
           shuffle=False, modify=None):
    """Expected membership follows the authored indices, independent of fitted axes."""
    m = doc.modelspace()
    slots = [(i, j) for j in range(rows) for i in range(sum(widths))]
    rng = random.Random(17278)
    if shuffle:
        rng.shuffle(slots)
    banks = [[], []]
    for i, j in slots:
        side = int(i >= widths[0])
        x, y = 48 + i * dx + side * (gap - dx), 64 + j * dy
        xy = modify(i, j, x, y) if modify else (x, y)
        if xy is None:
            continue
        x, y = xy
        p = Vec2(reflect * x + rng.uniform(-noise, noise), y + rng.uniform(-noise, noise))
        center = (p.rotate_deg(angle) + Vec2(offset)) / scale
        circle = m.add_circle(center, radius / scale, dxfattribs={"layer": layer})
        banks[side].append(circle.dxf.handle)
    return banks


class BankReadback(unittest.TestCase):
    def setUp(self):
        ROOT.mkdir(exist_ok=True, parents=True)
        tmp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "source.dxf"

    def infer(self, doc, **options):
        doc.saveas(self.path)
        before = records.digest(self.path)
        result = infer_features(ezdxf.readfile(self.path), tolerance_mm=.01, **options)
        self.assertEqual(records.digest(self.path), before)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertTrue(result["requires_review"])
        return result

    def check_pair(self, r, banks, gap, confidence="medium"):
        features = r["features"]
        self.assertEqual(len(features), 2)
        self.assertCountEqual([f["members"] for f in features], [sorted(b) for b in banks])
        self.assertTrue(set(features[0]["members"]).isdisjoint(features[1]["members"]))
        self.assertEqual(r["summary"]["pattern_circles"], sum(map(len, banks)))
        self.assertEqual(r["summary"]["ungrouped_eligible_circles"], 0)
        for f in features:
            self.assertEqual(f["kind"], "hole_array")
            self.assertEqual(f["confidence"], confidence)
            self.assertIn("hole_function_unverified", f["uncertainties"])
            self.assertIn("partition_intent_unverified", f["uncertainties"])
            self.assertIn("aligned_rectangular_banks", f["evidence"])
            p = f["parameters"]
            self.assertEqual(math.prod(p["shape"]), len(f["members"]))
            self.assertLessEqual(p["max_error_mm"], .01)
            self.assertAlmostEqual(p["partition"]["center_gap_mm"], gap, delta=.003)
            self.assertAlmostEqual(p["partition"]["pitch_mm"], 12, delta=.003)

    def test_authored_twenty_by_twenty_five_across_old_cutoff(self):
        for gap in (26.375, 26.4, 26.5):
            with self.subTest(gap=gap):
                doc = ezdxf.new("R2010", units=4)
                banks = panels(doc, widths=(20, 20), rows=25, gap=gap)
                r = self.infer(doc, changed_handles=banks[0][0].lower())
                self.check_pair(r, banks, gap)
                self.assertEqual(r["summary"]["limits"], {})
                self.assertEqual(r["impact"]["peer_handles"], sorted(banks[0][1:]))
                self.assertEqual(r["impact"]["unlinked_handles"], [])
                for f in r["features"]:
                    p = f["parameters"]
                    self.assertEqual(p["shape"], [25, 20])
                    self.assertEqual(p["pitch_mm"], [16, 12])
                    self.assertEqual(p["center_mm"], [162 + (228 + gap) * (banks[1][0] in f["members"]), 256])
                    self.assertEqual(p["direction_deg"], 90)

    def test_transforms_permutation_physical_scale_and_unequal_widths(self):
        for unit, scale, angle, reflect, gap in ((1, 25.4, 29, -1, 25.1), (6, 1000, 90, 1, 26.375),
                                                 (0, .1, 137, -1, 26.5), (4, 1, 45, 1, 21.75)):
            with self.subTest(unit=unit):
                doc = ezdxf.new(units=unit)
                banks = panels(doc, widths=(4, 9), rows=8, gap=gap, noise=.0005, shuffle=True,
                               offset=(100020, -315009), angle=angle, reflect=reflect,
                               scale=scale, layer="0")
                r = self.infer(doc, mm_per_unit=scale if not unit else None)
                self.check_pair(r, banks, gap, "low")
                for f in r["features"]:
                    direction = f["parameters"]["partition"]["direction_deg"]
                    self.assertAlmostEqual(math.remainder(direction - angle, 180), 0, delta=.002)

    def test_regular_grid_keeps_one_membership(self):
        doc = ezdxf.new(units=4)
        banks = panels(doc, gap=12, angle=35)
        feature, = self.infer(doc)["features"]
        self.assertEqual(feature["members"], sorted(sum(banks, [])))
        self.assertNotIn("partition", feature["parameters"])

    def test_integer_gap_is_compatible_with_missing_station_even_after_rotation(self):
        for angle, gap in ((0, 24), (5, 24), (83, 24), (39, 24.01), (45, 36)):
            with self.subTest(angle=angle, gap=gap):
                doc = ezdxf.new(units=4)
                panels(doc, widths=(4, 4), rows=4, gap=gap, angle=angle, offset=(-3280, 4270))
                r = self.infer(doc)
                self.assertEqual(len(r["features"]), 0)
                self.assertEqual(r["summary"]["ungrouped_eligible_circles"], 32)
                self.assertEqual(r["summary"]["ambiguous_partition_circles"], 32)
                self.assertEqual(r["summary"]["limits"], {})

    def test_closed_uncertainty_boundary_survives_large_offsets(self):
        # Two spans of four steps each give pitch uncertainty 4*.01/8.
        # At two steps the closed ambiguous interval is 24 +/- (.02+.01).
        for gap in (23.9699, 23.97, 24.03, 24.0301):
            with self.subTest(gap=gap):
                doc = ezdxf.new(units=4)
                for i in range(20):
                    panels(doc, angle=i*9, offset=(10000*i, -20000*i), layer=f"HOLE{i}", gap=gap)
                r = self.infer(doc)
                inside = 23.97 <= gap <= 24.03
                self.assertEqual(r["summary"]["ambiguous_partition_circles"], 1200 if inside else 0)
                self.assertEqual(len(r["features"]), 0 if inside else 40)

    def test_partial_staggered_overlapping_and_nonunique_splits_are_not_rescued(self):
        for label, kwargs in [
                ("missing", dict(modify=lambda i,j,x,y: None if (i,j)==(2,3) else (x,y))),
                ("duplicate", dict(modify=lambda i,j,x,y: (x-12,y) if (i,j)==(2,3) else (x,y))),
                ("misregistered", dict(modify=lambda i,j,x,y: (x, y+.08*(i>=5)))),
                ("drift", dict(modify=lambda i,j,x,y: (x+.1*((i,j)==(2,3)), y))),
                ("different pitch", dict(modify=lambda i,j,x,y: (x+.25*max(i-5,0),y))),
                ("two axes", dict(modify=lambda i,j,x,y: (x,y+18*(j>=3)))),
                ("three banks", dict(modify=lambda i,j,x,y: (x+14.375*(i>=8),y),widths=(5,7))),
                ("slight shift", dict(gap=12.12)), ("no clear strip", dict(gap=17.95)),
                ("same nearest station", dict(gap=12.12, radius=.02)),
                ("half station tie", dict(gap=18, radius=.25)),
                ("intersecting", dict(gap=5)), ("touching", dict(radius=6)),
                ("short side", dict(widths=(2, 6))), ("two rows", dict(rows=2)),
                ("single row", dict(rows=1)), ("no group", dict(layer="DIM"))]:
            with self.subTest(label=label):
                doc = ezdxf.new(units=4)
                panels(doc, **kwargs)
                r = self.infer(doc)
                self.assertEqual(len(r["features"]), 0)
                self.assertEqual(r["summary"]["pattern_circles"], 0)

    def test_cohort_is_not_salvaged_from_a_subset_or_a_guide(self):
        doc = ezdxf.new(units=4)
        m = doc.modelspace()
        banks = panels(doc, angle=43)
        guide = m.add_circle((800, 200), 40, dxfattribs={"layer": "AXIS"})
        ring = [m.add_circle(Vec2(800, 200) + Vec2.from_deg_angle(60*i, 40), 3,
                             dxfattribs={"layer": "HOLE"}).dxf.handle for i in range(6)]
        r = self.infer(doc)
        feature, = r["features"]
        self.assertEqual(feature["members"], sorted(ring))
        self.assertEqual(feature["support"], [guide.dxf.handle])
        self.assertEqual(r["summary"]["ungrouped_eligible_circles"], sum(map(len, banks)))

    def test_distinct_layers_radii_and_nonmembers_conserve_counts(self):
        doc = ezdxf.new(units=4)
        a = panels(doc, layer="安装孔", angle=31)
        b = panels(doc, layer="安装孔", radius=2, offset=(300, 0), angle=28)
        c = panels(doc, layer="B", offset=(0, 700), angle=43)
        panels(doc, layer="ANNO")
        doc.modelspace().add_circle((5, 6), 4)
        r = self.infer(doc)
        self.assertCountEqual([f["members"] for f in r["features"]], [sorted(b) for b in a+b+c])
        self.assertEqual(r["summary"]["circles"], 241)
        self.assertEqual(r["summary"]["pattern_circles"], 180)
        self.assertEqual(r["summary"]["ungrouped_eligible_circles"], 1)

    def test_cross_bank_dimension_is_direct_evidence_not_a_peer_bridge(self):
        doc = ezdxf.new(units=4)
        banks = panels(doc)
        m = doc.modelspace()
        def dimension(a, b):
            dim = m.add_linear_dim((0, 12), doc.entitydb[a].dxf.center, doc.entitydb[b].dxf.center)
            dim.render()
            return dim.dimension.dxf.handle
        direct = dimension(banks[0][0], banks[1][0])
        peer = dimension(banks[0][1], banks[0][2])
        dimension(banks[1][1], banks[1][2])
        r = self.infer(doc)
        impact = impact_for(json.loads(json.dumps(r)), banks[0][0])
        self.assertEqual(impact["peer_handles"], sorted(banks[0][1:]))
        self.assertEqual(impact["direct_dimensions"], [direct])
        self.assertEqual(impact["peer_dimensions"], [peer])
        self.assertFalse(any(d["association_verified"] for d in r["dependencies"]))

    def test_coverage_exclusions_selection_and_budget_still_control_inspection(self):
        doc = ezdxf.new(units=4)
        banks = panels(doc)
        m = doc.modelspace()
        text = m.add_text("detail").dxf.handle
        m.add_circle((10, 10, 25), 3)
        doc.saveas(self.path)
        r = inspect_drawing(self.path, tolerance_mm=.01, changed_handles=[text, banks[1][0]],
                            boundary_layers=["HOLE"])
        self.check_pair(r["semantics"], banks, 26.375)
        s = r["summary"]
        self.assertEqual(s["state"], "incomplete")
        self.assertEqual(s["out_of_scope_changes"], [text])
        self.assertEqual(s["out_of_scope_change_count"], 1)
        self.assertEqual(s["features"]["excluded_geometry"], 1)
        self.assertTrue({"excluded_geometry", "changed_entity_out_of_scope"} <= set(s["limitations"]))
        self.assertEqual(s["network_layers"], ["hole"])
        self.assertEqual(s["network_layers"], r["topology"]["scope"]["boundary_layers"])
        self.assertFalse(s["across_all_layers_verified"] or s["approval"])
        self.assertEqual(s["features"]["geometric_patterns"], {"circle_array": 2})
        self.assertFalse(s["features"]["functional_roles_verified"])
        self.assertEqual(s["impact"]["peer_handles"], 29)
        short = inspect_drawing(self.path, tolerance_mm=.01, max_entities=59)
        self.assertIsNone(short["semantics"])
        self.assertIn("entity_budget", short["summary"]["limitations"])

    def test_guide_budget_is_still_incomplete_after_geometric_recovery(self):
        doc = ezdxf.new(units=4)
        banks = panels(doc)
        for i in range(257):
            doc.modelspace().add_circle((123, 108), 200+i, dxfattribs={"layer": "AXIS"})
        doc.saveas(self.path)
        r = inspect_drawing(self.path, tolerance_mm=.01, boundary_layers=["HOLE"])
        self.check_pair(r["semantics"], banks, 26.375)
        self.assertEqual(r["summary"]["features"]["limits"], {"guide_probes": 60})
        self.assertEqual(r["summary"]["state"], "incomplete")
        self.assertIn("feature_budget", r["summary"]["limitations"])
        self.assertTrue(r["semantics"]["impact"]["search_limited"])

    def test_a_wide_legacy_split_does_not_lose_edit_context(self):
        doc = ezdxf.new(units=4)
        banks = panels(doc, gap=36)
        r = self.infer(doc, changed_handles=banks[1][0])
        self.assertEqual(r["summary"]["ambiguous_partition_circles"], 60)
        self.assertEqual(r["impact"]["peer_handles"], sorted(banks[1][1:]))
        for f in r["features"]:
            self.assertIn("possible_missing_stations", f["uncertainties"])
            self.assertNotIn("aligned_rectangular_banks", f["evidence"])

    def test_balanced_duplicate_and_hole_cannot_pass_on_projection_counts(self):
        def swap(i, j, x, y):
            # Keep each row and column count unchanged, with two doubly occupied slots.
            return (x, y + 16) if (i, j) == (7, 2) else (x, y - 16) if (i, j) == (8, 3) else (x, y)

        doc = ezdxf.new(units=4)
        panels(doc, modify=swap)
        r = self.infer(doc)
        self.assertEqual(r["features"], [])
        self.assertEqual(r["summary"]["ungrouped_eligible_circles"], 60)

    def test_large_rotated_banks_and_no_implicit_cartesian_grid(self):
        doc = ezdxf.new(units=4)
        banks = panels(doc, widths=(64, 64), rows=64, angle=31, shuffle=True)
        r = self.infer(doc)
        self.check_pair(r, banks, 26.375)
        self.assertLess(len(json.dumps(r["summary"])), 512)
        self.assertEqual(r["summary"]["limits"], {})
        sparse = ezdxf.new(units=4)
        m = sparse.modelspace()
        for i in range(4096):
            m.add_circle((12*i, 17*((i*2549) % 4096)), 3)
        self.assertEqual(self.infer(sparse)["summary"]["pattern_circles"], 0)

    def test_seeded_aspect_ratios_do_not_fragment_into_rows(self):
        # Include long transverse steps and a non-square pitch. World-axis
        # splitting can otherwise emit many short rows, or only parts of rows.
        doc = ezdxf.new(units=4)
        rng = random.Random(4451)
        expected = {}
        ambiguous = 0
        for i in range(128):
            widths = rng.randint(3, 8), rng.randint(3, 9)
            rows = rng.randint(3, 9)
            angle = rng.uniform(-180, 180)
            dx, dy = rng.uniform(4, 36), rng.uniform(4, 36)
            missing = i % 4 == 3
            gap = dx * (2 if missing else rng.choice([1.73, 1.91, 2.095, 2.19, 2.2, 2.28, 2.68]))
            banks = panels(doc, widths=widths, rows=rows, dx=dx, dy=dy, gap=gap,
                           radius=.11*min(dx, dy), angle=angle, offset=(731*i, -1620*i),
                           layer=f"HOLE{i}", noise=.0005, shuffle=True)
            if missing:
                ambiguous += sum(map(len, banks))
            else:
                expected.update((tuple(sorted(b)), gap) for b in banks)
        r = self.infer(doc)
        self.assertEqual(len(r["features"]), len(expected))
        for f in r["features"]:
            gap = expected.pop(tuple(f["members"]))
            self.assertAlmostEqual(f["parameters"]["partition"]["center_gap_mm"], gap, delta=.003)
        self.assertFalse(expected)
        self.assertEqual(r["summary"]["ungrouped_eligible_circles"], ambiguous)
        self.assertEqual(r["summary"]["ambiguous_partition_circles"], ambiguous)

    def revision_source(self):
        entities = [dict(id=f"h{i}-{j}", type="circle", layer="HOLE", source="test",
                         center=[48+12*i+14.375*(i>=4), 64+16*j], radius=3)
                    for j in range(5) for i in range(8)]
        job = dict(version=2, units="mm", title="plate", drawing_id="T01",
                   layers={"HOLE": {"weight": 35}}, entities=entities,
                   requirements=[dict(id="Q", scope="required", source="test",
                                      statement="Keep positions", entities=[e["id"] for e in entities])])
        dxf.save_new(dxf.build(job), self.path)
        doc = ezdxf.readfile(self.path)
        ids = dxf.indexed(doc.modelspace())
        left = sorted(ids[f"h{i}-{j}"].dxf.handle for i in range(4) for j in range(5))
        return job, doc, left

    def test_breaking_a_newly_recognized_bank_blocks_revision(self):
        job, doc, left = self.revision_source()
        out = self.path.parent / "result"
        request = dict(input_sha256=records.digest(self.path),
                       operations=[dict(op="move", id="h1-1", delta=[0, 1], reason="break lattice")])
        with self.assertRaisesRegex(ValueError, "feature"):
            records.revise(job, doc, self.path, request, out)
        self.assertEqual(records.digest(self.path), request["input_sha256"])
        self.assertFalse((out/"revised.dxf").exists())
        review = json.loads((out/"revision-failure.json").read_bytes())["impact"]
        self.assertFalse(review["association_verified"])
        self.assertEqual(review["lost_features"][0]["members"], left)
        self.assertEqual(len(review["before"]["peer_handles"]), 19)

    def test_rigid_shift_across_old_cutoff_keeps_revision_membership(self):
        job, doc, left = self.revision_source()
        out = self.path.parent / "result"
        ops = [dict(op="move", id=f"h{i}-{j}", delta=[-.125, 0], reason="rigid shift")
               for i in range(4) for j in range(5)]
        request = dict(input_sha256=records.digest(self.path), operations=ops)
        records.revise(job, doc, self.path, request, out)
        review = json.loads((out/"revision.json").read_bytes())["impact"]
        self.assertEqual(review["lost_features"], [])
        self.assertEqual(review["new_features"], [])
        self.assertEqual(review["before"]["changed_handles"], left)
        self.assertEqual(review["before"]["feature_ids"], review["after"]["feature_ids"])
        self.assertTrue(review["requires_review"])
        new = infer_features(ezdxf.readfile(out/"revised.dxf"))
        self.assertEqual(len(new["features"]), 2)
        for f in new["features"]:
            self.assertAlmostEqual(f["parameters"]["partition"]["center_gap_mm"], 26.5)
