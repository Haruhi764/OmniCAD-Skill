"""Portable unit checks plus two suites requiring previously recorded COM exports."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import independent_readback as ir


def change(entity, code, value, occurrence=0):
    index = [i for i,(k,_) in enumerate(entity.tags) if k==code][occurrence]
    entity.tags[index] = code,str(value)


def require_recordings():
    """An absent archive is optional for discovery. A broken archive is not."""
    try:
        root = ir.directory(ir.ROOT)
    except FileNotFoundError:
        root = None
    if root is not None:
        for case in ir.CASES:
            try:
                ir.check_path(root/f"com-{case}-01")
            except FileNotFoundError:
                continue
            return
    raise unittest.SkipTest("专门复验需要六份既有 COM 导出包，当前源码树没有快照")


class PortableChecks(unittest.TestCase):
    """Only isolated tag/geometry fragments and path contracts. No capture substitutes."""

    def test_malformed_and_ambiguous_inputs_fail_closed(self):
        with self.assertRaises(ValueError):
            list(ir.records(b"0\nSECTION\n2\nHEADER\n"))
        with self.assertRaises(ValueError):
            ir.Record([(0,"LINE"),(1001,"SATURNCAD"),(1000,"A"),(1000,"B")]).identity()
        with self.assertRaises(ValueError):
            ir.capture("../elsewhere")
        with self.assertRaises(ValueError):
            ir.destination("../bad")
        self.assertFalse(ir.raw_plot_evidence(b"/PageMode /UseOutlines",b"changed")["only_blank_second_mode"])

    def test_utf8_xdata_and_aligned_text(self):
        tags = "0\nTEXT\n1\n校核\n10\n0\n20\n3\n72\n1\n11\n4\n21\n3\n"
        tags += "1001\nACAD\n1000\nDSTYLE\n1001\nSATURNCAD\n1000\nlabel\n0\nEOF\n"
        record, = ir.records(tags.replace("\n","\r\n").encode("utf-8-sig"))
        self.assertEqual((record.identity(),ir.content(record)), ("label","校核"))
        moved = deepcopy(record)
        change(moved,10,2)
        self.assertTrue(ir.same(ir.semantic(record),ir.semantic(moved)))
        self.assertIn("10",ir.raw_delta(record,moved))
        change(moved,11,5)
        self.assertFalse(ir.same(ir.semantic(record),ir.semantic(moved)))

    def test_finite_segments_and_arc_witnesses(self):
        edge = ((0,0),(3,0))
        self.assertTrue(ir.incident((2,0),edge))
        self.assertFalse(ir.incident((4,0),edge))
        self.assertFalse(ir.incident((2,.01),edge))
        arc, = ir.curves(ir.Record([(0,"ARC"),(10,"0"),(20,"0"),(40,"5"),(50,"0"),(51,"90")]))
        self.assertTrue(ir.incident((3,4),arc))
        self.assertFalse(ir.incident((-3,4),arc))

    def test_units_precision_and_paper_bounds(self):
        style = {144:1,277:4,78:0}
        self.assertEqual(ir.expected_label(72,style),"6'-0\"")
        with self.assertRaises(ValueError):
            ir.expected_label(72.25,style)
        self.assertEqual(ir.expected_label(37.50,{144:1,277:2,78:8,271:2,278:46}),"37.5")
        page = {"viewport_mm":[5,5,105,65],"target":(10,20),"mm_per_model":.5}
        self.assertEqual(ir.project((20,30),page),(60,40))
        self.assertFalse(ir.inside([4,5,105,65],page["viewport_mm"]))

    def test_duplicate_page_mode_remains_an_original_failure(self):
        token = b"/PageMode /UseOutlines"
        original = b"/PageMode /UseOC "+token
        fixed = original.replace(token,b" "*len(token))
        change_info = ir.raw_plot_evidence(original,fixed)
        self.assertTrue(change_info["duplicate_original"])
        self.assertTrue(change_info["only_blank_second_mode"])
        self.assertFalse(ir.raw_plot_evidence(original,fixed+b" ")["only_blank_second_mode"])

    def test_snapshot_boundary_before_any_writes(self):
        with patch.object(Path,"mkdir") as mkdir:
            for output in (Path("."), Path("nested")):
                with self.assertRaises(ValueError):
                    ir.destination("run",Path.cwd(),output)
            with self.assertRaises(ValueError):
                ir.directory(Path("../other"))
            mkdir.assert_not_called()

    def test_default_run_name_is_still_exclusive(self):
        with patch.object(ir,"directory",side_effect=lambda path, **kw: path), \
             patch.object(ir,"check_path"), \
             patch.object(Path,"mkdir",autospec=True,side_effect=[None,FileExistsError]) as mkdir:
            with self.assertRaises(FileExistsError):
                ir.destination("already_used")
        mkdir.assert_called_with(ir.ROOT/"independent-readback"/"already_used")

    def test_absent_archive_only_skips_specialised_checks(self):
        with patch.object(ir,"directory",side_effect=FileNotFoundError):
            with self.assertRaises(unittest.SkipTest):
                require_recordings()
        with patch.object(ir,"directory",side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                require_recordings()
        with patch.object(ir,"directory",return_value=Path(".")), \
             patch.object(ir,"check_path",side_effect=[FileNotFoundError(),Path("partial")]):
            require_recordings()  # Even one remaining package must trigger validation.

    def test_explicit_paths_and_missing_input_report_an_error(self):
        with patch.object(ir,"destination",return_value=Path("results/one")) as target, \
             patch.object(ir,"capture",side_effect=FileNotFoundError) as reader, \
             patch.object(ir,"write_new") as writer, patch("builtins.print"):
            code = ir.main(["--snapshot-root","captures","--output-root","results","--run","one"])
        self.assertEqual(code,2)
        target.assert_called_once_with("one",Path("captures"),Path("results"))
        self.assertEqual([c.args for c in reader.call_args_list],[(k,Path("captures")) for k in ir.CASES])
        self.assertEqual(writer.call_args.args[0],Path("results/one/summary.json"))
        self.assertTrue(all(r["alerts"] for r in writer.call_args.args[1]))


class Captures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_recordings()
        cls.rows = {k:ir.capture(k) for k in ir.CASES}

    def test_explicit_snapshot_retains_original_failures(self):
        # Read actual exports again; intercept writes only. No files in the source tree.
        source = ir.ROOT.absolute()
        with patch.object(ir,"ROOT",Path("unused-default")), \
             patch.object(Path,"mkdir",autospec=True) as mkdir, \
             patch.object(ir,"write_new") as writer, patch("builtins.print"):
            status = ir.main(["--snapshot-root",str(source),"--output-root",".","--run","separate"])
        self.assertEqual(status,1)
        mkdir.assert_called_with(Path("separate"))
        self.assertEqual(writer.call_count,len(ir.CASES)+1)
        for case, call in zip(ir.CASES,writer.call_args_list):
            self.assertEqual(call.args[0],Path("separate")/(case+".json"))
            self.assertEqual(call.args[1],self.rows[case])
        self.assertEqual(writer.call_args.args[1],[ir.summary(self.rows[k]) for k in ir.CASES])

    def test_hash_chain_and_read_only_capture(self):
        for case, result in self.rows.items():
            provenance = result["provenance"]
            self.assertTrue(provenance["working_matches_request"])
            if case == "office":
                self.assertIsNone(provenance["working_matches_seed"])
            else:
                self.assertTrue(provenance["working_matches_seed"])
            self.assertTrue(result["historical_context"]["readback_hash_matches"])
            self.assertFalse(result["historical_context"]["release_ready_by_manifest"])
            for name,digest in result["input_sha256"].items():
                data = (ir.ROOT/f"com-{case}-01"/name).read_bytes()
                self.assertEqual(ir.digest(data),digest)

    def test_exact_model_inventory_both_sides(self):
        expected = {"office":576,"inch":354,"M-01":57,"M-03":318,"C-01":101,"S-01":100}
        total = Counter()
        for case,row in self.rows.items():
            with self.subTest(case=case):
                self.assertFalse(row["alerts"])
                self.assertFalse(row["missing"] or row["added"])
                self.assertEqual(row["counts"][0],row["counts"][1])
                self.assertEqual(len(row["entities"]),expected[case])
                self.assertTrue(all(e["core_equal"] and e["pens"][0]==e["pens"][1]
                                    for e in row["entities"].values()))
                total.update(row["counts"][1])
        self.assertEqual(total, Counter(LINE=524,CIRCLE=355,LWPOLYLINE=301,TEXT=112,HATCH=106,
                                        DIMENSION=66,MULTILEADER=24,ARC=15,MTEXT=1,ELLIPSE=1,SPLINE=1))

    def test_dimension_cache_witness_and_default_changes(self):
        changes = Counter()
        for row in self.rows.values():
            for name,entries in row["observations"].items():
                changes[name] += len(entries)
            for key,pair in row["dimensions"].items():
                for side in ("working","readback"):
                    item = pair[side]
                    self.assertFalse(item["alerts"],key)
                    axis = int(item["angle"] == 90)
                    length = abs(item["start"][axis]-item["end"][axis])
                    self.assertAlmostEqual(length,item["model_length"])
                    self.assertEqual(len(item["display"]),1)
                    if row["case"] != "inch":
                        self.assertEqual(float(item["display"][0]),length)
                self.assertIsNone(pair["working"]["value42"])
                self.assertEqual(float(pair["readback"]["value42"]),-1)
        self.assertEqual(changes["dimension_block"],6)
        self.assertEqual(changes["computed_text_origin"],60)
        self.assertEqual(changes["unused_alignment_point_removed"],52)
        self.assertEqual(changes["dimension_value42"],66)
        self.assertAlmostEqual(self.rows["M-01"]["dimensions"]["face.pitch"]["readback"]["end"][1],
                               186.12972234093593)
        widths = [self.rows["M-03"]["dimensions"][f"plan.width.{i}"]["readback"]["model_length"]
                  for i in range(1,17)]
        self.assertEqual(sum(widths),652)
        self.assertEqual(widths[:8],list(reversed(widths[8:])))

    def test_inches_label_and_anonymous_block_references(self):
        inch = self.rows["inch"]
        for key,value,label in (("face-width",126,"10'-6\""),("face-height",72,"6'-0\"")):
            item = inch["dimensions"][key]["readback"]
            self.assertEqual(item["style"][277],4)
            self.assertAlmostEqual(item["length_mm"],value*25.4)
            self.assertEqual(item["display"],[label])
        self.assertEqual(inch["dimensions"]["face-width"]["working"]["block"],"*D1")
        self.assertEqual(inch["dimensions"]["face-width"]["readback"]["block"],"*D0")
        self.assertEqual(len(inch["leaders"]),24)
        self.assertEqual(Counter(a["line_count"] for a,b in inch["leaders"].values()), {1:16,2:8})
        for key,(a,b) in inch["leaders"].items():
            self.assertEqual(a["context"] & 0xffffffff,0xc1000000)
            self.assertEqual(b["context"] & 0xffffffff,0xc0000000)
            line_count = 2 if int(key[-2:]) % 3 == 0 else 1
            self.assertEqual(a["line_count"],line_count)
            self.assertEqual(b["line_count"],line_count)
            self.assertEqual(a["branches"],[-1056964608]*line_count)
            self.assertEqual(len(b["branches"]),0)
        old,new = inch["entities"]["legend-flex"]["spline"]
        self.assertEqual(old["fit"],new["fit"])
        self.assertEqual((len(old["control"]),len(new["control"]),len(new["knots"])),(0,6,10))
        self.assertLess(new["fit_residual_max"],1e-9)

    def test_paper_frame_and_view_projection(self):
        for case,scale in zip(ir.CASES,(150,12,1,2,75,5)):
            pages = self.rows[case]["layout"]
            self.assertEqual([p["viewport_id"] for p in pages],[3,2])
            self.assertEqual([p["plot_table"] for p in pages],["","monochrome.ctb"])
            for p in pages:
                self.assertFalse(p["alerts"])
                self.assertAlmostEqual(p["denominator"],scale)
                self.assertEqual(p["unit_mm"],25.4 if case=="inch" else 1)
                self.assertTrue(p["flags"] & 16384)
                w,h = (431.8,279.4) if case=="inch" else (420,297)
                for actual,expected in zip(p["frame_mm"],(10,10,w-10,h-10)):
                    self.assertAlmostEqual(actual,expected)
                for actual,expected in zip(p["viewport_mm"],(17,17,w-17,h-17)):
                    self.assertAlmostEqual(actual,expected)
                self.assertTrue(ir.inside(p["model_control_bounds_mm"],p["viewport_mm"]))

    def test_original_pdf_failure_is_not_lost_to_repair(self):
        for row in self.rows.values():
            self.assertEqual(len(row["original_failures"]),2)
            for pair in row["original_plot_pairs"]:
                self.assertEqual(pair["original_modes"],["UseOC","UseOutlines"])
                self.assertEqual(pair["derived_modes"],["UseOC"])
                self.assertNotEqual(pair["original_sha256"],pair["derived_sha256"])
                self.assertTrue(pair["only_blank_second_mode"])
            self.assertTrue(row["same_plotted_content"])

    def test_real_plot_ink_pens_and_dimension_layers(self):
        counts = Counter()
        for case,row in self.rows.items():
            p = row["plot"]
            self.assertEqual(p["text"],row["second_plot"]["text"])
            self.assertFalse(p["missing"] or p["extra"] or p["text_box_intersections"])
            self.assertEqual(p["rgb_operators"],["0 0 0 RG","0 0 0 rg"])
            self.assertEqual(p["disabled_ocg"],[""])
            self.assertFalse(p["projected"]["unmatched"])
            self.assertFalse(p["projected"]["unused_loops"])
            self.assertEqual(len(p["text_origin_errors_mm"]),row["counts"][1]["TEXT"])
            self.assertLess(max(p["text_origin_errors_mm"].values()),.1)
            counts.update(p["projected"]["matched"])
            counts["ink"] += len(p["text"])
            for text in p["text"]:
                self.assertTrue(ir.inside(text["ink_mm"],p["clip_mm"]))
            for item in p["dimensions"].values():
                self.assertEqual(item["text_ocg"],"MEASURE" if case=="inch" else "DIM")
                self.assertLess(item["ink_centre_offset_mm"],.1)
                self.assertEqual(item["expected"],p["text"][item["text_index"]]["value"])
                counts["dimensions"] += 1
                for line in item["lines"]:
                    self.assertEqual(line["ocg"],"0")
                    self.assertLess(line["max_endpoint_delta_mm"],.1)
                    self.assertAlmostEqual(line["pen_mm"],4*25.4/600)
                    counts["segments"] += 1
        self.assertEqual(counts,Counter(ink=204,dimensions=66,segments=263,CIRCLE=355,leader_tips=32,
                                         ELLIPSE=1,full_lines=507,centreline_endpoints_only=17))


class FaultInjection(unittest.TestCase):
    """Changes to parsed objects only. The captured bytes are never replaced."""
    @classmethod
    def setUpClass(cls):
        require_recordings()
        cls.pairs = {}
        for case in ("M-01","inch"):
            folder = ir.check_path(ir.ROOT/f"com-{case}-01")
            state, out = ir.check_path(folder/"state"), ir.check_path(folder/"out")
            request, = state.glob("*.request.json")
            sheet = json.loads(ir.check_path(request).read_text("utf-8-sig"))["sheet"]
            cls.pairs[case] = (ir.Drawing(ir.check_path(out/"working.dxf").read_bytes()),
                               ir.Drawing(ir.check_path(out/"readback.dxf").read_bytes()),sheet)

    def compare(self, mutate, case="M-01"):
        w,base,sheet = self.pairs[case]
        modified = deepcopy(base)
        mutate(modified)
        return ir.compare(w,modified,sheet)

    def test_deletion_and_unrelated_replacement_cannot_cancel(self):
        def replace(doc):
            doc.model["unexpected"] = doc.model.pop("face.bore0")
        result = self.compare(replace)
        self.assertEqual(result["counts"][0],result["counts"][1])
        self.assertEqual(result["missing"],["face.bore0"])
        self.assertEqual(result["added"],["unexpected"])
        self.assertIn("entity_set",result["alerts"])

    def test_entity_type_and_geometric_change(self):
        result = self.compare(lambda d:change(d.model["face.bore0"],0,"ARC"))
        self.assertIn("entity_type:face.bore0",result["alerts"])
        result = self.compare(lambda d:change(d.model["face.bore0"],40,22.01))
        self.assertIn("definition:face.bore0",result["alerts"])

    def test_same_horizontal_value_with_floating_end_is_detected(self):
        result = self.compare(lambda d:change(d.model["face.pitch"],24,186))
        self.assertEqual(result["dimensions"]["face.pitch"]["readback"]["model_length"],198)
        self.assertIn("readback:face.pitch:witness_2",result["alerts"])

    def test_stale_measurement_and_fake_cached_text(self):
        def fake(doc):
            change(doc.model["face.pitch"],42,197)
            change(next(r for r in doc.blocks["*D0"] if r.kind=="MTEXT"),1,"197")
        alerts = self.compare(fake)["alerts"]
        self.assertIn("readback:face.pitch:cache_text",alerts)
        self.assertIn("readback:face.pitch:value_42",alerts)
        result = self.compare(lambda d:change(d.model["face.pitch"],1,"198"))
        self.assertIn("readback:face.pitch:automatic_label",result["alerts"])

    def test_wrong_anonymous_block_and_moved_arrow(self):
        alerts = self.compare(lambda d:change(d.model["face.pitch"],2,"*D2"))["alerts"]
        self.assertIn("readback:face.pitch:cache_tips",alerts)
        self.assertIn("readback:face.pitch:cache_text",alerts)
        def move(doc):
            change(next(r for r in doc.blocks["*D0"] if r.kind=="INSERT"),10,92)
        self.assertIn("readback:face.pitch:cache_tips",self.compare(move)["alerts"])

    def test_realigned_text_and_text_content(self):
        for code,val in ((11,1),(1,"替换文字")):
            result = self.compare(lambda d:change(d.model["title.text4"],code,val))
            self.assertIn("text:title.text4",result["alerts"])

    def test_colour_weight_and_visibility_are_independent(self):
        for code,val in ((62,1),(370,80),(60,1),(420,123456)):
            result = self.compare(lambda d:d.model["face.bore0"].tags.append((code,str(val))))
            self.assertIn("appearance:face.bore0",result["alerts"])
        result = self.compare(lambda d:change(d.layers["edge"],370,50))
        self.assertIn("layer:edge",result["alerts"])
        self.assertIn("appearance:face.bore0",result["alerts"])

    def test_view_crop_unlocked_status_and_units(self):
        def edit_view(doc):
            view = next(e for e in doc.paper["*Paper_Space"] if e.kind=="VIEWPORT" and e.integer(69)!=1)
            change(view,90,0)
            change(view,45,30)
        alerts = self.compare(edit_view)["alerts"]
        for reason in ("view_scale","view_visible","geometry_in_view"):
            self.assertIn("readback:layout:"+reason,alerts)
        result = self.compare(lambda d:change(d.layouts["OMNICAD_SHEET"],72,1),"inch")
        self.assertIn("readback:layout:units",result["alerts"])

    def test_spline_with_unchanged_fit_data_but_bad_control_point(self):
        result = self.compare(lambda d:change(d.model["legend-flex"],20,7,1),"inch")
        self.assertIn("spline_fit:legend-flex",result["alerts"])

    def test_leader_text_and_branch_location(self):
        result = self.compare(lambda d:change(d.model["bankIN00"],304,"IN XX"),"inch")
        self.assertIn("text:bankIN00",result["alerts"])
        result = self.compare(lambda d:change(d.model["bankIN00"],10,34,2),"inch")
        self.assertIn("definition:bankIN00",result["alerts"])

    def test_pdf_crosscheck_detects_changed_baseline_even_when_alignment_point_survives(self):
        _,base,sheet = self.pairs["M-01"]
        doc = deepcopy(base)
        text = doc.model["title.text4"]
        original = ir.anchor(text)
        change(text,10,text.num(10)+2)
        self.assertEqual(original,ir.anchor(text))
        source = ir.ROOT/"com-M-01-01"/"out"/"raw-plot.pdf"
        report = ir.plot_check(ir.check_path(source).read_bytes(),doc,ir.layout(doc,sheet))
        self.assertIn("plot_text_transform:title.text4",report["alerts"])

    def test_pointer_specific_geometry_equal_counts_do_not_hide_moved_label(self):
        _,base,sheet = self.pairs["M-01"]
        doc = deepcopy(base)
        e = doc.model["face.pitch"]
        change(e,11,e.num(11)+5)
        source = ir.ROOT/"com-M-01-01"/"out"/"raw-plot.pdf"
        report = ir.plot_check(ir.check_path(source).read_bytes(),doc,ir.layout(doc,sheet))
        self.assertFalse(report["missing"] or report["extra"])
        self.assertIn("plot_label_position:face.pitch",report["alerts"])
