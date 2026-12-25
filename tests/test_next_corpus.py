"""Round-trip and geometric invariants of the original engineering drawings."""
from itertools import combinations
import math
from pathlib import Path
import tempfile
import unittest

import ezdxf
from ezdxf import bbox
from ezdxf.math import Vec2

from examples.engineering import SCENES, multiview
from examples.engineering.__main__ import check, export
from saturncad import dxf, manifest

IDS = set("A-01 A-02 A-03 C-01 C-02 S-01 P-01 M-01 M-02 M-03 L-01 W-01".split())
EVIDENCE = Path(__file__).resolve().parents[1] / ".local" / "evidence" / "corpus"


def xy(entity):
    return [Vec2(p) for p in entity.get_points("xy")]


def bounds(entity):
    extent = bbox.extents([entity])
    return Vec2(extent.extmin), Vec2(extent.extmax)


def size(entity):
    a, b = bounds(entity)
    return tuple(round(v, 6) for v in b-a)


def parts(index, prefix):
    return [e for k, e in index.items() if k.startswith(prefix)]


def on_edge(p, edge):
    """Exact witness incidence, including native finite arcs of bulged polylines."""
    tol = 1e-5
    if edge.dxftype() == "LINE":
        a, b = Vec2(edge.dxf.start), Vec2(edge.dxf.end)
        t = max(0, min(1, (p-a).dot(b-a)/(b-a).dot(b-a)))
        return (a+t*(b-a)).distance(p) < tol
    v = p-Vec2(edge.dxf.center)
    if abs(v.magnitude-edge.dxf.radius) >= tol:
        return False
    if edge.dxftype() == "CIRCLE":
        return True
    a, b = edge.dxf.start_angle, edge.dxf.end_angle
    return (v.angle_deg-a+tol) % 360 < (b-a) % 360 + 2*tol


class Corpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=EVIDENCE)
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.reports = export(cls.root)
        cls.docs = {code: ezdxf.readfile(cls.root / f"{code}.dxf") for code in IDS}
        cls.entities = {k: dxf.indexed(doc.modelspace()) for k, doc in cls.docs.items()}

    def test_exact_inventory_reproducible_sources_and_exclusive_output(self):
        self.assertEqual(set(self.reports), IDS)
        files = {f"{i}.{ext}" for i in IDS for ext in ("dxf", "json")} | {"M-01V.dxf"}
        self.assertEqual({p.name for p in self.root.iterdir()}, files)
        for recipe in SCENES:
            job = recipe()
            self.assertEqual(manifest.load(self.root / (job["drawing_id"]+".json")), job)
        with self.assertRaises(FileExistsError):
            export(self.root)
        other = self.root/"occupied"
        other.mkdir()
        (other/"keep.txt").write_text("保留", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            export(other)
        self.assertEqual([v.name for v in other.iterdir()], ["keep.txt"])
        self.assertEqual((other/"keep.txt").read_text(encoding="utf-8"), "保留")

    def test_all_sheets_are_tagged_and_keep_human_review(self):
        for code, doc in self.docs.items():
            with self.subTest(sheet=code):
                job = manifest.load(self.root / f"{code}.json")
                index = self.entities[code]
                self.assertEqual(doc.units, 4)
                self.assertEqual(len(doc.modelspace()), len(index))
                self.assertEqual(set(index), {e["id"] for e in job["entities"]})
                self.assertEqual({i for r in job["requirements"] for i in r["entities"]}, set(index))
                self.assertTrue(all(q["visual"] and q["scope"] == "required" for q in job["requirements"]))
                self.assertTrue(any("\u4e00" <= c <= "\u9fff" for c in job["title"]))
                self.assertEqual(doc.layouts.active_layout().name, dxf.LAYOUT)
                views = [v for v in doc.layouts.get(dxf.LAYOUT).query("VIEWPORT") if v.dxf.id != 1]
                self.assertEqual(len(views), 1)
                self.assertTrue(views[0].dxf.flags & 16384)
                self.assertAlmostEqual(views[0].dxf.view_height/views[0].dxf.height,
                                       job["sheet"]["scale_denominator"])
                report = self.reports[code]
                for flag in ("sheet_errors", "entity_errors", "duplicates", "possible_text_overlaps",
                             "audit_fixes", "audit_errors", "internal_notes", "layers_bad"):
                    self.assertFalse(report[flag], flag)
                findings = report["drafting"]["findings"]
                self.assertEqual({f["severity"] for f in findings}, {"C"})
                self.assertTrue({"dimension_association_review", "standard_clause_review"} <=
                                {f["check"] for f in findings})

    def test_all_native_dimensions_touch_geometry_and_show_the_measurement(self):
        for code, index in self.entities.items():
            outlines = []
            for key, e in index.items():
                if key.startswith("title.") or e.dxf.layer not in {"CUT", "EDGE", "FINE", "GLASS"}:
                    continue
                if e.dxftype() == "LWPOLYLINE":
                    outlines.extend(e.virtual_entities())
                elif e.dxftype() in ("CIRCLE", "ARC", "LINE"):
                    outlines.append(e)
            for key, dimension in index.items():
                if dimension.dxftype() != "DIMENSION":
                    continue
                with self.subTest(sheet=code, dimension=key):
                    self.assertEqual(dimension.dxf.text, "<>")
                    start = Vec2(dimension.dxf.defpoint2)
                    end = Vec2(dimension.dxf.defpoint3)
                    value = abs((end-start).dot(Vec2.from_deg_angle(dimension.dxf.angle)))
                    self.assertAlmostEqual(dimension.get_measurement(), value)
                    labels = [t.plain_text() for t in dimension.virtual_entities() if t.dxftype() == "MTEXT"]
                    self.assertEqual(len(labels), 1)
                    self.assertTrue(labels[0].endswith(f"{value:g}"), labels)
                    for p in (start, end):
                        self.assertTrue(any(on_edge(p, o) for o in outlines), p)

    def test_floor_openings_and_stair_rises_agree_across_three_drawings(self):
        plan, facade, stair = (self.entities[f"A-0{n}"] for n in range(1, 4))
        for j in range(2):
            self.assertEqual(size(plan[f"floor{j+1}.stair"]), (3200, 6300))
            self.assertEqual(size(stair["plan.stair"]), (3200, 6300))
            for side, widths in (("south", [3000]*5), ("east", [2200]*6)):
                windows = parts(facade, f"{side}.window.{j}.")
                self.assertEqual([size(w)[0] for w in windows], widths)
                facade_origin = bounds(facade[side+".wall"])[0]
                axis = int(side == "east")
                witness = Vec2(plan[f"floor{j+1}.width.1"].dxf.defpoint2)
                glazing = [(Vec2(e.dxf.start)-witness, Vec2(e.dxf.end)-witness)
                           for e in parts(plan, f"floor{j+1}.") if e.dxf.layer == "GLASS" and e.dxftype() == "LINE"]
                for i, win in enumerate(windows):
                    left, right = [q.x-facade_origin.x for q in bounds(win)]
                    spans = [(left, right)]
                    if side == "south" and i == 2 and not j:
                        spans = [(left, left+500), (right-500, right)]
                    for a, b in spans:
                        self.assertTrue(any((p[axis], q[axis]) == (a, b) and
                                            p[1-axis] == (20340 if axis else 60) for p, q in glazing))
        for j, name in enumerate(("lower", "upper")):
            poly = xy(stair["section."+name])
            moves = [b-a for a, b in zip(poly, poly[1:])]
            self.assertEqual(moves.count(Vec2(0, 150)), 12)
            self.assertEqual(moves.count(Vec2(300*(-1)**j, 0)), 11)
            for floor in ("floor1", "floor2"):
                risers = parts(plan, f"{floor}.riser.{j}.")
                self.assertEqual(len(risers), 12)
                self.assertEqual({size(e) for e in risers}, {(1500, 0)})
                self.assertEqual(risers[-1].dxf.start.y-risers[0].dxf.start.y, 3300)
        self.assertEqual(stair["section.floor"].get_measurement(),
                         facade["south.storeys.1"].get_measurement())
        self.assertEqual(stair["section.floor"].get_measurement(), 3600)

    def test_bridge_bearings_sections_and_extreme_span(self):
        c = self.entities["C-01"]
        start = bounds(c["end.footing"])[0]
        origin = bounds(c["long.footing"])[0]
        for i, x in enumerate((2700, 5700, 8700, 11700)):
            for family in ("pad", "pile", "girder", "bearing"):
                low, high = bounds(c[f"end.{family}{i}"])
                self.assertAlmostEqual((low.x+high.x)/2-start.x, x)
            self.assertEqual(bounds(c[f"end.pad{i}"])[0].y-start.y, 7950)
            self.assertEqual(bounds(c[f"end.girder{i}"])[1].y-start.y, 10050)
        for tag in ("pad0", "bearing0", "pile0", "footing"):
            self.assertEqual([p.y-origin.y for p in bounds(c["long."+tag])],
                             [p.y-start.y for p in bounds(c["end."+tag])])
        self.assertEqual(bounds(c["long.deck"])[1].y-origin.y, 10450+120*2700/7200)
        t = self.entities["C-02"]
        length, width = size(t["plan.outline"])
        self.assertEqual(length/width, 52.5)
        self.assertEqual([size(e) for e in parts(t, "side.span")], [(21000, 4500)]*8)
        self.assertEqual(t["side.bays.total"].get_measurement(), length)
        self.assertEqual(len(parts(t, "side.pier")), 9)

    def test_column_anchors_and_unobstructed_workshop_aisle(self):
        s = self.entities["S-01"]
        self.assertEqual(size(s["plan.plate"]), (640, 560))
        self.assertEqual(size(s["front.plate"]), (640, 32))
        corner = xy(s["plan.plate"])[0]
        rods = [s[f"plan.rod{i}"] for i in range(4)]
        self.assertEqual({tuple(Vec2(c.dxf.center)-corner) for c in rods},
                         {(70, 70), (570, 70), (70, 490), (570, 490)})
        for i in (0, 1):
            rod = xy(s[f"front.anchor{i}"])
            self.assertEqual(rod[-1].x-rod[0].x, rods[i].dxf.radius*2)
            self.assertEqual((rod[-1].x+rod[0].x)/2-xy(s["front.plate"])[0].x,
                             rods[i].dxf.center.x-corner.x)
        hall = self.entities["P-01"]
        low = hall["hall.bays.2"].dxf.defpoint2.y
        high = hall["hall.bays.2"].dxf.defpoint3.y
        self.assertEqual(high-low, 4800)
        equipment = parts(hall, "cells.")
        self.assertEqual(len([e for e in equipment if e.dxftype() == "TEXT"]), 8)
        for e in equipment:
            a, b = bounds(e)
            self.assertTrue(b.y < low or a.y > high)

    def test_rocker_has_tangent_arcs_and_open_slot_in_section(self):
        r = self.entities["M-01"]
        edges = list(r["face.envelope"].virtual_entities())
        self.assertEqual([e.dxftype() for e in edges], ["ARC", "LINE", "ARC", "LINE"])
        for i, radius in ((0, 52), (2, 35)):
            arc = edges[i]
            self.assertAlmostEqual(arc.dxf.radius, radius)
            self.assertTrue(Vec2(arc.dxf.center).isclose(Vec2(r[f"face.bore{i//2}"].dxf.center)))
            for line, point in ((edges[i-1], arc.start_point), (edges[i+1], arc.end_point)):
                self.assertTrue(on_edge(Vec2(point), line))
                self.assertAlmostEqual((point-arc.dxf.center).dot(line.dxf.end-line.dxf.start), 0)
        a, b = bounds(r["face.slot"])
        self.assertEqual(size(r["face.slot"]), (84, 20))
        ribs = sorted((bounds(p)[0].x, bounds(p)[1].x) for p in parts(r, "cut.rib"))
        self.assertEqual((ribs[1][1], ribs[2][0]), (a.x, b.x))
        for i, gap in ((0, 0), (1, 2)):
            self.assertEqual(ribs[gap+1][0]-ribs[gap][1], 2*r[f"face.bore{i}"].dxf.radius)

    def test_triangular_pitch_ligaments_and_actual_section_intersections(self):
        plate = self.entities["M-02"]
        origin = Vec2(plate["plate.rim480"].dxf.center)
        tubes, bolts = parts(plate, "plate.tube."), parts(plate, "plate.bolt")
        self.assertEqual((len(tubes), len(bolts)), (294, 24))
        self.assertEqual(plate["schedule.value0"].dxf.text, "294 × Φ25")
        centres = [Vec2(e.dxf.center)-origin for e in tubes]
        self.assertEqual({e.dxf.radius for e in tubes}, {12.5})
        self.assertAlmostEqual(min(a.distance(b) for a,b in combinations(centres, 2)), 40)
        self.assertLess(max(p.magnitude for p in centres)+12.5, 397)
        self.assertEqual(len({(round(p.x, 6), round(p.y, 6)) for p in centres}), 294)
        for p in centres:
            row = round(p.y/(20*math.sqrt(3)))
            self.assertNotEqual(row, 0)
            self.assertAlmostEqual(p.y, row*20*math.sqrt(3))
            self.assertAlmostEqual(p.x % 40, (row % 2)*20)
        for i, bolt in enumerate(bolts):
            v = Vec2(bolt.dxf.center)-origin
            self.assertAlmostEqual(v.magnitude, 440)
            self.assertAlmostEqual(v.distance(Vec2.from_deg_angle(15*i, 440)), 0)
            self.assertEqual(bolt.dxf.radius, 11)
        intervals = sorted((a.y, b.y) for a, b in map(bounds, parts(plate, "cut.land")))
        gaps = [(a[1], b[0]) for a, b in zip(intervals, intervals[1:])]
        hits = sorted((e.dxf.center.y-e.dxf.radius, e.dxf.center.y+e.dxf.radius)
                      for e in tubes+bolts if abs(e.dxf.center.x-origin.x) < 1e-6)
        self.assertEqual(len(hits), 12)
        self.assertEqual(len(gaps), len(hits))
        for pair, expected in zip(gaps, hits):
            self.assertLess(math.dist(pair, expected), 1e-6)

    def test_nonuniform_chain_and_jaw_centres(self):
        r = self.entities["M-03"]
        dims = [r[f"plan.width.{i}"] for i in range(1, 17)]
        self.assertGreater(len({e.get_measurement() for e in dims}), 4)
        self.assertEqual(sum(d.get_measurement() for d in dims), 652)
        self.assertEqual(r["plan.width.total"].get_measurement(), size(r["front.rail"])[0])
        for i, d in enumerate(dims):
            lo, hi = d.dxf.defpoint2.x, d.dxf.defpoint3.x
            self.assertEqual([p.x for p in bounds(r[f"front.jaw{i}"])], [lo, hi])
            for y in (26, 102):
                centre = r[f"plan.bore{i}.{y}"].dxf.center
                self.assertEqual(centre.x, (lo+hi)/2)
                self.assertEqual(centre, r[f"plan.recess{i}.{y}"].dxf.center)
                self.assertEqual(centre.x, r[f"front.pin{i}"].dxf.center.x)

    def test_lake_bulges_and_culvert_hatch_islands(self):
        walk = self.entities["L-01"]
        for radius in (10000, 14000):
            ring = walk[f"walk.edge{radius}"]
            self.assertTrue(ring.closed)
            arcs = [e for e in ring.virtual_entities() if e.dxftype()=="ARC"]
            self.assertEqual([a.dxf.radius for a in arcs], [radius, radius])
            self.assertAlmostEqual(arcs[0].dxf.center.distance(arcs[1].dxf.center), 30000)
            self.assertEqual(size(ring), (30000+2*radius, 2*radius))
        self.assertEqual(walk["walk.overall"].get_measurement(), 58000)
        for curve in parts(walk, "bank.island"):
            self.assertEqual(curve.dxftype(), "SPLINE")
            self.assertEqual(tuple(curve.fit_points[0]), tuple(curve.fit_points[-1]))
        w = self.entities["W-01"]
        paths = list(w["section.concrete"].paths)
        self.assertEqual(len(paths), 3)
        for i in (0, 1):
            opening = w[f"section.opening{i}"]
            self.assertEqual(size(opening), (3000, 3000))
            self.assertEqual([Vec2(pt[:2]) for pt in paths[i+1].vertices], xy(opening))
            self.assertEqual(bounds(w[f"plan.wall{i+1}"])[0].x-bounds(w[f"plan.wall{i}"])[1].x, 3000)
        self.assertEqual(size(w["plan.wall1"]), (450, 5400))

    def test_three_locked_real_viewports_share_model_and_cover_their_targets(self):
        doc = ezdxf.readfile(self.root/"M-01V.dxf")
        index = dxf.indexed(doc.modelspace())
        self.assertEqual(set(index), set(self.entities["M-01"]))
        views = [v for v in doc.layouts.get("M-01V").query("VIEWPORT") if v.dxf.id != 1]
        self.assertEqual(len(views), 3)
        self.assertEqual(len({v.dxf.id for v in views}), 3)
        for a, b in combinations(views, 2):
            d = a.dxf.center-b.dxf.center
            self.assertTrue(abs(d.x)*2 > a.dxf.width+b.dxf.width or abs(d.y)*2 > a.dxf.height+b.dxf.height)
        for viewport, ratio, targets in zip(views, (1, 1.5, 2), (["face.envelope"],
                ["cut.rib0.-1", "cut.rib0.1"], ["cut.rib1.-1", "cut.rib1.1"])):
            v = viewport.dxf
            self.assertTrue(v.flags & 16384)
            self.assertAlmostEqual(v.height/v.view_height, ratio)
            self.assertIn("DIM", viewport.frozen_layers)
            for key in targets:
                self.assertNotIn(index[key].dxf.layer, viewport.frozen_layers)
                for point in bounds(index[key]):
                    offset = point-Vec2(v.view_center_point)
                    self.assertLess(2*abs(offset.x)*ratio, v.width)
                    self.assertLess(2*abs(offset.y)*ratio, v.height)
        views[-1].dxf.flags = 0
        with self.assertRaises(ValueError):
            multiview.check_layout(doc)

    def test_moved_tube_fails_readback_even_if_entity_counts_match(self):
        doc = ezdxf.readfile(self.root/"M-02.dxf")
        parts(dxf.indexed(doc.modelspace()), "plate.tube.")[0].translate(1, 0, 0)
        with self.assertRaisesRegex(ValueError, "plate.tube"):
            check(doc, manifest.load(self.root/"M-02.json"))
