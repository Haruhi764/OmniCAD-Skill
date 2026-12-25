"""Release coverage for physical plotting scales and annotation-only edits."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf

from saturncad import cli, draft_layout, dxf, omnigb, records, units
from test_v13 import job, linear, rectangle, spec


class LayoutBounds(unittest.TestCase):
    def test_matrix_keeps_witnesses_measured_values_and_geometry(self):
        # Build physically equivalent layouts across all supported model units.
        for density in (2, 5, 9):
            for scale in (1, 5, 50):
                for unit in units.MM:
                    for label in ("W", "Fixture station W-2026 / reviewed edge"):
                        with self.subTest(density=density, scale=scale, unit=unit, label=label):
                            self._assert_layout(density, scale, unit, label)

    def _assert_layout(self, density, scale, unit, label):
        factor = scale / units.MM[unit]
        members = [linear(f"span-{n}", n*12, (n+1)*12, -8) for n in range(density)]
        total = linear("overall", 0, density*12, -8)
        work = job([rectangle("part",0,0,density*12,24), *members, total,
                    spec("text","label",insert=[0,34],text=label,height=3)])
        work["units"] = unit
        work["sheet"].update(scale_denominator=scale, view_center=[50*factor,15*factor])
        work["drafting"].update(layout={"dimensions":[s["id"] for s in (*members,total)]},
                                chains=[{"id":"chain","dimensions":[s["id"] for s in members],"total":"overall"}])
        for item in work["entities"]:
            for name in ("start","end","base","insert"):
                if name in item:
                    item[name] = [value*factor for value in item[name]]
            if "points" in item:
                item["points"] = [[x*factor,y*factor] for x,y in item["points"]]
            for name in ("expected","height"):
                if name in item:
                    item[name] *= factor
        original = deepcopy(work)
        before = dxf.build(work)
        planned, report = draft_layout.plan(work,before)
        self.assertEqual(work,original)
        self.assertEqual(report["unplaced"],[])
        self.assertTrue(report["changes"])
        self.assertEqual(planned.keys(),original.keys())
        for key in planned.keys()-{"entities"}:
            self.assertEqual(planned[key],original[key])
        for first,last in zip(original["entities"],planned["entities"]):
            if first["type"] == "linear_dimension":
                self.assertEqual(first | {"base":last["base"]},last)
            else:
                self.assertEqual(first,last)
        after = dxf.build(planned)
        audit = dxf.audit(after,planned)
        self.assertTrue(records.clean(audit),audit)
        self.assertFalse(any(f["check"] in {"annotation_overlap","dimension_lines_cross_or_overlap"}
                             for f in audit["drafting"]["findings"]),audit["drafting"]["findings"])
        source = dxf.indexed(before.modelspace())
        for key, current in dxf.indexed(after.modelspace()).items():
            if current.dxftype() == "DIMENSION":
                previous = source[key]
                self.assertEqual(tuple(current.dxf.defpoint2),tuple(previous.dxf.defpoint2))
                self.assertEqual(tuple(current.dxf.defpoint3),tuple(previous.dxf.defpoint3))
                self.assertAlmostEqual(current.get_measurement()*units.MM[unit],
                                       previous.get_measurement()*units.MM[unit],places=7)

    def test_lane_exhaustion_keeps_input_and_emits_no_candidate(self):
        work = job([rectangle("part",0,0,120,22),linear("one",0,120),linear("two",6,110),
                    linear("three",12,90),linear("four",18,80),linear("five",24,70)])
        work["drafting"]["layout"] = {"dimensions":["one","two","three","four","five"],"max_lanes":1}
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, output, report = [folder/name for name in ("input.json","planned.json","report.json")]
            records.write_json(source,work)
            fingerprint = sha256(source.read_bytes()).digest()
            result,status = cli.run(cli.parser().parse_args(
                ["draft-layout",str(source),str(output),"--report",str(report)]))
            self.assertEqual(status,2)
            self.assertTrue(result["unplaced"])
            self.assertTrue(report.is_file())
            self.assertFalse(output.exists())
            self.assertEqual(sha256(source.read_bytes()).digest(),fingerprint)

    def test_manifest_output_dimensions_use_explicit_unassociated_witnesses(self):
        work = job([rectangle("part",0,0,80,22),linear("one",0,20),linear("two",0,80)])
        work["drafting"]["layout"] = {"dimensions":["one","two"]}
        planned, report = draft_layout.plan(work,dxf.build(work))
        self.assertEqual(report["unplaced"],[])
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"output.dxf"
            dxf.save_new(dxf.build(planned),path)
            doc = ezdxf.readfile(path)
            for entity in doc.modelspace().query("DIMENSION"):
                self.assertFalse(any("DIMASSOC" in (doc.entitydb.get(handle).dxftype())
                                     for handle in entity.get_reactors() if doc.entitydb.get(handle)))
            findings = dxf.audit(doc,planned)["drafting"]["findings"]
        self.assertIn("dimension_association_review",{e["check"] for e in findings})

    def test_all_profiles_change_styles_and_supply_evidence_to_readback(self):
        for profile in omnigb.PROFILES:
            with self.subTest(profile=profile):
                work = job([linear("span",0,50)],profile)
                drawing = dxf.build(work)
                entities = dxf.indexed(drawing.modelspace())
                expected = omnigb.style(work)
                self.assertEqual(entities["span"].override().get("dimtxt"),expected["dimtxt"])
                self.assertEqual(entities["span"].override().get("dimdec"),expected["dimdec"])
                audit = dxf.audit(drawing,work)
                self.assertTrue(records.clean(audit))
                self.assertEqual(audit["drafting"]["sources"],omnigb.sources(profile))
                work["drafting"]["paper"] = "A2"
                self.assertFalse(records.clean(dxf.audit(drawing,work)))
