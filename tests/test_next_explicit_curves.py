"""Offline contracts for the two standalone explicit-curve drawings."""
from collections import Counter, defaultdict
import configparser
from copy import deepcopy
from fractions import Fraction as Q
import json
from math import dist, hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

# The isolated test run must not depend on a user config, font cache or desktop.
with (patch.object(configparser.ConfigParser, "read", return_value=[]),
      patch.object(Path, "expanduser", return_value=Path.cwd()),
      patch.object(Path, "exists", lambda p: p.name == "font_manager_cache.json"),
      patch.object(Path, "read_text", return_value='{"version":2,"font-faces":[]}')):
    import ezdxf

from examples.engineering import SCENES, explicit_curves as ec
from examples.engineering.imperial import inspection_panel
from examples.engineering.landscape import waterfront
from saturncad import dxf, manifest, records, topology

EVIDENCE = Path(".local/evidence/explicit-curves")
# Fixed stations, independent of both the variant generator and its check report.
STATIONS = {
    "bank.island0": [(38200, 26400), (41100, 28650), (45600, 29340), (49800, 27850),
                     (51200, 24640), (47900, 23350), (44200, 23900), (40700, 24070), (38200, 26400)],
    "bank.island1": [(38200, 26820), (41100, 29070), (45600, 29760), (49800, 28270),
                     (51620, 24640), (47900, 22930), (44200, 23480), (40700, 23650), (38200, 26820)],
    "legend-flex": [(122, 5), (124, 6), (127, 4), (129, 5)],
}


def raw_splines(path):
    """Direct ASCII observations, before any library-generated default values."""
    text = path.read_text(encoding="utf-8-sig").splitlines()
    pairs = [(int(k), v.strip()) for k, v in zip(text[::2], text[1::2], strict=True)]
    starts = [i for i, (k, _) in enumerate(pairs) if k == 0]
    for i, j in zip(starts, starts[1:]):
        if pairs[i] == (0, "SPLINE"):
            row = defaultdict(list)
            for k, v in pairs[i:j]:
                row[k].append(v)
            yield row


def basis_point(cp, knots, t):
    """Cox basis recurrence, separate from de Boor evaluation in the example."""
    if t == knots[-1]:
        return cp[-1]
    basis = [int(x <= t < y) for x, y in zip(knots, knots[1:])]
    for d in range(1, 4):
        nxt = []
        for i in range(len(basis)-1):
            a, b, c, e = knots[i], knots[i+1], knots[i+d], knots[i+d+1]
            left = (t-a)*basis[i]/(c-a) if c > a else 0
            right = (e-t)*basis[i+1]/(e-b) if e > b else 0
            nxt.append(left+right)
        basis = nxt
    return tuple(sum(v*w for v, w in zip(axis, basis, strict=True)) for axis in zip(*cp))


def derivatives(cp, knots, degree):
    """Obtain endpoint derivatives via reduced control nets on [0, 1]."""
    return [tuple(degree*(v-u)/(knots[i+degree+1]-knots[i+1]) for u, v in zip(a, b))
            for i, (a, b) in enumerate(zip(cp, cp[1:]))]


class SavedVariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        folder = TemporaryDirectory(dir=EVIDENCE)
        cls.addClassCleanup(folder.cleanup)
        cls.out = Path(folder.name)
        cls.reports = ec.export(cls.out)

    def read(self, name):
        return ezdxf.readfile(self.out / (name+".dxf"))

    def test_independent_sources_and_visible_numbers(self):
        self.assertIn(waterfront, SCENES)
        self.assertNotIn(ec.variant, SCENES)
        for recipe, code in ((waterfront, "L-01E"), (inspection_panel, "I-01E")):
            base = recipe()
            snapshot = deepcopy(base)
            job = ec.variant(base)
            self.assertEqual(base, snapshot)
            self.assertEqual(recipe(), snapshot)
            self.assertEqual(job["drawing_id"], code)
            self.assertEqual(job["required_formats"], ["dxf"])
            for field in ("sheet", "layers", "units"):
                self.assertEqual(job[field], snapshot[field])
            self.assertEqual(job["requirements"][:-1], snapshot["requirements"])
            self.assertTrue(job["requirements"][-1]["visual"])
            self.assertEqual(records.specification_digest(job),
                             records.specification_digest(manifest.load(self.out / (code+".json"))))
            doc = self.read(code)
            self.assertIn(code, [e.dxf.text for e in doc.modelspace().query("TEXT")])
            self.assertNotIn(base["drawing_id"], [e.dxf.text for e in doc.modelspace().query("TEXT")])
            for old, new in zip(snapshot["entities"], job["entities"], strict=True):
                if old["type"] == "spline":
                    self.assertEqual([tuple(p) for p in old["points"]], STATIONS[old["id"]])
                    self.assertNotIn("points", new)
                    self.assertIn("control_points", new)
                    self.assertEqual(old["layer"], new["layer"])
                elif old["id"] not in {"title.text1", "no", "view", "title"}:
                    self.assertEqual(old, new)

    def test_manifest_and_dxf_engineering_audits(self):
        for code, units, count, dims in (("L-01E", 4, 249, 3), ("I-01E", 1, 354, 2)):
            doc = self.read(code)
            self.assertEqual((doc.units, len(doc.modelspace())), (units, count))
            loaded = manifest.load(self.out / (code+".json"))
            report = dxf.audit(doc, loaded)
            self.assertTrue(records.clean(report), report)
            self.assertTrue(report["units_match"] and report["measurement_match"])
            self.assertEqual(report["entity_types"]["DIMENSION"], dims)
            self.assertEqual(report["audit_fixes"], 0)
            self.assertFalse(report["sheet_errors"])
            if code == "L-01E":
                self.assertTrue(all(f["severity"] == "C" for f in report["drafting"]["findings"]))
            else:
                self.assertEqual(report["entity_types"]["MULTILEADER"], 24)
                self.assertEqual(len(doc.modelspace().query("CIRCLE")), 240)

    def test_source_and_artifact_digests(self):
        for code, source in (("L-01E", waterfront), ("I-01E", inspection_panel)):
            saved = json.loads((self.out / (code+".checks.json")).read_text(encoding="utf-8"))
            self.assertEqual(saved["source_sha256"], records.specification_digest(source()))
            self.assertEqual(set(saved["files"]), {code+".json", code+".dxf"})
            for name, digest in saved["files"].items():
                self.assertEqual(records.digest(self.out/name), digest)
            self.assertEqual(saved["curves"], self.reports[code]["curves"])

    def test_reject_existing_output_without_writes(self):
        before = {p.name: records.digest(p) for p in self.out.iterdir()}
        with self.assertRaises(FileExistsError):
            ec.export(self.out)
        self.assertEqual({p.name: records.digest(p) for p in self.out.iterdir()}, before)

    def test_preserve_review_and_uncertain_separation_as_failures(self):
        scan = dict(self.reports["L-01E"]["topology"], status="review", by_severity={"review": 1})
        cases = [(topology, "inspect_topology", scan, "topology"),
                 (ec, "island_separation", {"separation_proved": False}, "islands")]
        for module, name, result, key in cases:
            with self.subTest(name=name), TemporaryDirectory(dir=EVIDENCE) as folder:
                with patch.object(module, name, return_value=result):
                    with self.assertRaisesRegex(ValueError, "L-01E"):
                        ec.export(folder)
                saved = json.loads((Path(folder)/"L-01E.checks.json").read_bytes())
                self.assertEqual(saved[key], result)
                self.assertFalse((Path(folder)/"I-01E.dxf").exists())

    def test_no_hidden_fit_points_or_weights(self):
        seen = Counter()
        for code in self.reports:
            for row in raw_splines(self.out / (code+".dxf")):
                self.assertEqual(row[1001], ["SATURNCAD"])
                key, = row[1000]
                seen[key] += 1
                n = len(STATIONS[key])
                self.assertEqual([int(row[c][0]) for c in range(70, 75)],
                                 [int(code == "L-01E"), 3, n+6, n+2, 0])
                self.assertEqual(len(row[40]), n+6)
                self.assertTrue(all(len(row[c]) == n+2 for c in (10, 20, 30)))
                self.assertFalse(set(row) & {11, 21, 31, 12, 13, 41})
                self.assertTrue(all(float(v) == 0 for v in row[30]))
        self.assertEqual(seen, Counter(STATIONS.keys()))

    def test_all_stations_and_both_boundaries_from_saved_numbers(self):
        for code in self.reports:
            closed = code == "L-01E"
            mm = 1 if closed else 25.4
            for row in raw_splines(self.out / (code+".dxf")):
                key, = row[1000]
                pts = STATIONS[key]
                cp = list(zip(map(Q, row[10]), map(Q, row[20]), strict=True))
                k = list(map(Q, row[40]))
                t = [0.]
                for (x, y), (u, v) in zip(pts, pts[1:]):
                    step = (x-u)**2+(y-v)**2 if closed else hypot(x-u, y-v)
                    t.append(t[-1]+step)
                self.assertEqual(k[:4], [0]*4)
                self.assertEqual(k[-4:], [k[-1]]*4)
                self.assertTrue(all(a < b for a, b in zip(k[3:-4], k[4:-3])))
                for value, target, p in zip(k[3:-3], t, pts, strict=True):
                    self.assertAlmostEqual(float(value), target, delta=1e-13)
                    delta = [x-y for x, y in zip(basis_point(cp, k, value), p)]
                    self.assertLess(hypot(*delta)*mm, 1e-7)
                u = [v/k[-1] for v in k]
                d1 = derivatives(cp, u, 3)
                d2 = derivatives(d1, u[1:-1], 2)
                if closed:
                    self.assertEqual(cp[0], cp[-1])
                    self.assertLess(dist(d1[0], d1[-1]), 1e-6)
                    self.assertLess(dist(d2[0], d2[-1]), 1e-6)
                else:
                    self.assertNotEqual(cp[0], cp[-1])
                    for end in (d2[0], d2[-1]):
                        self.assertLess(hypot(*end)*mm, 1e-6)
                measured = self.reports[code]["curves"][key]
                for field in ("station_errors_mm", "tool_station_errors_mm",
                              "join_errors_mm", "boundary_errors_mm"):
                    self.assertLess(max(measured[field]), 1e-6)

    def test_complete_whole_sheet_and_selected_curves(self):
        for code, closed, opened in (("L-01E", 2, 0), ("I-01E", 0, 1)):
            doc = self.read(code)
            full = self.reports[code]["topology"]
            self.assertTrue(full["complete"])
            self.assertEqual(full["status"], "no_findings")
            self.assertFalse(full["coverage"]["skipped_types"])
            self.assertEqual(full["limits"]["max_segments"], 200000)
            self.assertEqual(full["tolerance_mm"], .01)
            self.assertAlmostEqual(full["resolution"]["max_chord_error_mm"], .00125)
            entities = doc.modelspace().query("SPLINE")
            selected = topology.inspect_topology(doc, handles=[e.dxf.handle for e in entities],
                boundary_layers=[e.dxf.layer for e in entities] if closed else [])
            self.assertEqual(selected["status"], "no_findings")
            self.assertEqual(selected["counts"]["closed_paths"], closed)
            self.assertEqual(selected["counts"]["open_paths"], opened)
            self.assertEqual(selected["counts"]["approximate_paths"], closed+opened)

    def test_cross_layer_island_separation_and_common_layer_check(self):
        doc = self.read("L-01E")
        a, b = doc.modelspace().query("SPLINE")
        self.assertNotEqual(a.dxf.layer, b.dxf.layer)
        self.assertTrue(self.reports["L-01E"]["islands"]["separation_proved"])
        self.assertFalse(ec.island_separation(a, a)["separation_proved"])
        # Temporary copy in memory only. Exercise the ordinary pairwise checker.
        b.dxf.layer = a.dxf.layer
        result = topology.inspect_topology(doc, handles=[a.dxf.handle, b.dxf.handle],
                                           boundary_layers=[a.dxf.layer])
        self.assertEqual(result["status"], "no_findings")
        self.assertEqual(result["counts"]["closed_paths"], 2)

    def test_original_fit_only_scope_is_still_incomplete(self):
        for recipe, count in ((waterfront, 2), (inspection_panel, 1)):
            src = recipe()
            doc = dxf.build(src)
            curves = doc.modelspace().query("SPLINE")
            result = topology.inspect_topology(doc, handles=[e.dxf.handle for e in curves])
            self.assertFalse(result["complete"])
            self.assertEqual(result["by_code"], {"unsupported_spline": count})
            self.assertTrue(all(len(e.fit_points) and not len(e.control_points) for e in curves))


class RejectInvalidExamples(unittest.TestCase):
    def test_consecutive_duplicate_or_wrong_endpoint_policy(self):
        p = [(0, 0), (1, 1), (2, 1), (3, 4)]
        for q, closed in ((p, True), (p+[p[0]], False), (p[:2]+p[1:], False)):
            with self.assertRaises(ValueError):
                ec.control_net(q, closed=closed)

    def test_wrong_clamp_parameter_or_plane(self):
        pts = STATIONS["legend-flex"]
        net = ec.control_net(pts, closed=False)
        for mode in ("multiple", "scaled", "plane", "periodic", "control"):
            with self.subTest(mode=mode):
                doc = ezdxf.new("R2018")
                cp, k = deepcopy(net["control_points"]), list(net["knots"])
                if mode == "multiple":
                    k[4] = k[5]
                elif mode == "scaled":
                    k = [2*v for v in k]
                elif mode == "plane":
                    cp[1].append(.001)
                elif mode == "control":
                    cp[2][1] += .01
                e = doc.modelspace().add_open_spline(cp, degree=3, knots=k)
                if mode == "periodic":
                    e.dxf.flags |= 2
                with self.assertRaises(ValueError):
                    ec.verify_curve(e, pts, closed=False, mm_per_unit=25.4)

    def test_bad_scale_cannot_hide_a_moved_station(self):
        pts = STATIONS["legend-flex"]
        net = ec.control_net(pts, closed=False)
        net["control_points"][1][0] += 1
        curve = ezdxf.new().modelspace().add_open_spline(
            net["control_points"], degree=3, knots=net["knots"])
        for scale in (0., -1., float("nan"), float("inf")):
            with self.subTest(scale=scale), self.assertRaisesRegex(ValueError, "unit scale"):
                ec.verify_curve(curve, pts, closed=False, mm_per_unit=scale)

    def test_interpolation_alone_cannot_validate_the_boundary(self):
        # The added y coefficients vanish at every integer station, yet change
        # the end derivatives. A checker comparing only the fit points misses it.
        examples = [
            ([(0, 0), (1, 0), (2, 0), (3, 0)], [0, -3, 1, 1, -3, 0], False),
            ([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)], [0, -7, 3, 0, -3, 7, 0], True)]
        for pts, changes, closed in examples:
            with self.subTest(closed=closed):
                net = ec.control_net(pts, closed=closed)
                cp = [(x, y+r) for (x, y), r in zip(net["control_points"], changes, strict=True)]
                doc = ezdxf.new("R2018")
                e = doc.modelspace().add_open_spline(cp, degree=3, knots=net["knots"])
                e.closed = closed
                for u, p in enumerate(pts):
                    self.assertLess(dist(basis_point(cp, net["knots"], u), p), 1e-12)
                with self.assertRaisesRegex(ValueError, "endpoint condition"):
                    ec.verify_curve(e, pts, closed=closed, mm_per_unit=1)


if __name__ == "__main__":
    unittest.main()
