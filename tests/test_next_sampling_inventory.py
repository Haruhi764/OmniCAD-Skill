"""Generated, tagged model inventories and independent export fault injection."""
from dataclasses import FrozenInstanceError
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from ezdxf.math import Vec2
from ezdxf.render import ConnectionSide

from saturncad import backend, dxf, native_sampling as sampling, records


def tag(entity, value):
    entity.set_xdata(dxf.APPID, [(1000, value)])
    return entity


def all_classes():
    """DXF class fixtures only, not a dimension graphics acceptance test."""
    doc = ezdxf.new("R2018")
    doc.appids.new(dxf.APPID)
    space = doc.modelspace()
    space.add_line((0, 0), (1, 1))
    space.add_circle((0, 0), 1)
    space.add_arc((0, 0), 2, 0, 40)
    space.add_lwpolyline([(1, 1), (2, 1)])
    space.add_text("A")
    space.add_mtext("B")
    space.add_hatch().paths.add_polyline_path([(0, 0), (0, 1), (1, 1)], is_closed=True)
    for subtype in (0, 1, 3, 4, 5):
        space.new_entity("DIMENSION", dxfattribs={"defpoint": (1, 2, 0), "dimtype": subtype | 32 | 128})
    space.new_entity("TOLERANCE", dxfattribs={"insert": (0, 0), "content": "T"})
    leader = space.add_multileader_mtext()
    leader.set_content("TEST")
    leader.add_leader_line(ConnectionSide.left, [Vec2(0, 0), Vec2(5, 2)])
    leader.build(insert=Vec2(9, 4))
    space.add_leader([(0, 0), (1, 1), (2, 1)])
    space.add_ellipse((0, 0), major_axis=(2, 0), ratio=.5)
    space.add_spline([(0, 0), (1, 3), (2, 4)])
    doc.blocks.new("Fixture").add_arc((0, 0), 3, 10, 30)
    space.add_blockref("Fixture", (2, 1))
    for i, entity in enumerate(space):
        tag(entity, f"editable-{i}")
    return doc


class InventoryTests(TestCase):
    def setUp(self):
        evidence = Path(".local/evidence/sampling")
        evidence.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=evidence)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.seed = self.root / "generated.dxf"
        self.out = self.root / "readback.dxf"
        doc = ezdxf.new("R2018")
        doc.appids.new(dxf.APPID)
        m = doc.modelspace()
        for index in range(3):
            tag(m.add_line((0, index), (10, index)), f"line-{index}")
        tag(m.add_solid([(0, 0), (2, 0), (1, 1)]), "triangle")
        tag(m.add_circle((0, 0), 2), "circle")
        doc.layout().add_arc((2, 3), 4, 0, 90)
        doc.blocks.new("inside").add_text("nested")
        dxf.save_new(doc, self.seed)
        self.plan = self.build(self.seed)
        self.edits = {k: h for k, (_, h) in self.plan.targets.items()}

    def build(self, path):
        return sampling.build_plan(path, expected_sha256=records.digest(path))

    def export(self, change=None):
        doc = ezdxf.readfile(self.seed)
        if change:
            change(doc.modelspace())
        dxf.save_new(doc, self.out)

    def verify(self):
        return sampling.verify_readback(self.plan, self.out, self.edits, model_count=5)

    def test_complete_inventory_excludes_paper_and_nested_entities(self):
        self.assertEqual(self.plan.model_count, 5)
        self.assertEqual(self.plan.counts, {"AcDbLine": 3, "AcDbCircle": 1, "SOLID": 1})
        self.assertEqual({k: i for k, (i, _) in self.plan.targets.items()}, {"AcDbLine": 0, "AcDbCircle": 4})
        self.assertEqual([m.entity_id for m in self.plan.members],
                         ["line-0", "line-1", "line-2", "triangle", "circle"])
        with self.assertRaises(FrozenInstanceError):
            self.plan.members[0].kind = "AcDbArc"
        self.plan.targets.clear()
        self.assertEqual(len(self.plan.targets), 2)

    def test_all_18_editable_classes_and_dimension_flags(self):
        doc = all_classes()
        dxf.save_new(doc, self.out)
        plan = self.build(self.out)
        self.assertEqual(len(plan.targets), 18)
        self.assertEqual(plan.counts, dict.fromkeys(backend.EDITABLE_KINDS, 1))
        self.assertEqual([m.kind for m in plan.members[7:12]],
                         ["AcDbRotatedDimension", "AcDbAlignedDimension", "AcDbDiametricDimension",
                          "AcDbRadialDimension", "AcDb3PointAngularDimension"])

    def test_windows_line_endings_and_paper_changes_do_not_change_model_membership(self):
        doc = ezdxf.readfile(self.seed)
        doc.layout().add_circle((0, 0), 2.)
        doc.blocks.get("inside").add_circle((0, 0), 1.)
        dxf.save_new(doc, self.out)
        self.out.write_bytes(self.out.read_bytes().replace(b"\n", b"\r\n"))
        proof = self.verify()
        self.assertEqual(proof["readback_sha256"], records.digest(self.out))
        self.assertNotEqual(proof["seed_sha256"], proof["readback_sha256"])

    def test_digest_required_and_change_after_planning_detected(self):
        for invalid in (None, "", "0"*64):
            with self.subTest(invalid=invalid), self.assertRaises(sampling.SamplingError):
                sampling.build_plan(self.seed, expected_sha256=invalid)
        self.export()
        self.seed.write_bytes(self.seed.read_bytes() + b"\n")
        with self.assertRaisesRegex(sampling.SamplingError, "Seed changed"):
            self.verify()
        with self.assertRaisesRegex(sampling.SamplingError, "Seed changed"):
            sampling.sample_inputs(object(), self.plan, expected_dwg=self.root / "drawing.dwg")

    def test_untagged_or_duplicate_ids_refuse_the_fast_path(self):
        for missing in (True, False):
            doc = ezdxf.readfile(self.seed)
            entity = doc.modelspace()[1]
            if missing:
                entity.discard_xdata(dxf.APPID)
            else:
                tag(entity, "line-0")
            path = self.root / f"bad-{missing}.dxf"
            dxf.save_new(doc, path)
            with self.subTest(missing=missing), self.assertRaises(sampling.SamplingError):
                self.build(path)

    def test_missing_or_repaired_raw_identifiers_cannot_disappear_in_parser(self):
        original = self.seed.read_text(encoding="utf-8")
        handle = self.plan.members[1].handle
        owner = self.plan.model_handle
        record = f"  5\n{handle}\n330\n{owner}\n100\nAcDbEntity"
        self.assertEqual(original.count(record), 1)
        for fault, bad in (("missing", f"330\n{owner}\n100\nAcDbEntity"),
                           ("owner", f"  5\n{handle}\n330\nBAD\n100\nAcDbEntity"),
                           ("duplicate", record.replace(handle, self.plan.members[0].handle, 1))):
            self.out.write_text(original.replace(record, bad), encoding="utf-8", newline="\n")
            with self.subTest(fault=fault), self.assertRaises(sampling.SamplingError):
                self.build(self.out)

    def test_unmapped_dimension_or_unknown_entity_never_skipped(self):
        for fault in ("point", "dim"):
            doc = ezdxf.readfile(self.seed)
            m = doc.modelspace()
            tag(m.add_point((0, 0)) if fault == "point" else
                m.new_entity("DIMENSION", dxfattribs={"dimtype": 34}), "unknown")
            path = self.root / (fault + ".dxf")
            dxf.save_new(doc, path)
            with self.subTest(fault=fault), self.assertRaises(sampling.SamplingError):
                self.build(path)

    def test_missing_negative_or_ambiguous_raw_dimension_flags_are_never_rotated_samples(self):
        doc = ezdxf.new("R2018")
        doc.appids.new(dxf.APPID)
        tag(doc.modelspace().new_entity("DIMENSION", dxfattribs={"dimtype": 32}), "dimension")
        dxf.save_new(doc, self.out)
        source = self.out.read_text(encoding="utf-8")
        flag = " 70\n32\n"
        self.assertEqual(source.count(flag), 1)
        for replacement in ("", " 70\n-16\n", " 70\n16\n", flag + flag):
            self.out.write_text(source.replace(flag, replacement), encoding="utf-8", newline="\n")
            with self.subTest(replacement=replacement), self.assertRaises(sampling.SamplingError):
                self.build(self.out)

    def test_ambiguous_paper_space_marker_is_rejected(self):
        raw = self.seed.read_text(encoding="utf-8")
        key = f"  5\n{self.plan.members[0].handle}\n330\n{self.plan.model_handle}\n100\nAcDbEntity\n"
        self.assertIn(key, raw)
        self.out.write_text(raw.replace(key, key + " 67\n2\n"), encoding="utf-8", newline="\n")
        with self.assertRaises(sampling.SamplingError):
            self.build(self.out)

    def test_changed_dimension_subtype_can_keep_handle_but_must_fail(self):
        original = self.root / "all.dxf"
        drawing = all_classes()
        dxf.save_new(drawing, original)
        plan = self.build(original)
        edits = {k: h for k, (_, h) in plan.targets.items()}
        drawing.modelspace().query("DIMENSION")[0].dxf.dimtype = 33
        dxf.save_new(drawing, self.out)
        with self.assertRaisesRegex(sampling.SamplingError, "counts"):
            sampling.verify_readback(plan, self.out, edits, model_count=18)

    def test_class_map_drift_does_not_silently_reduce_coverage(self):
        with patch.object(backend, "EDITABLE_KINDS", backend.EDITABLE_KINDS | {"AcDbFuture"}):
            with self.assertRaisesRegex(sampling.SamplingError, "mappings"):
                self.build(self.seed)

    def test_no_editable_member_is_not_evidence(self):
        doc = ezdxf.new("R2018")
        doc.appids.new(dxf.APPID)
        tag(doc.modelspace().add_solid([(0, 0), (1, 0), (0, 1)]), "only")
        dxf.save_new(doc, self.out)
        with self.assertRaisesRegex(sampling.SamplingError, "No editable"):
            self.build(self.out)

    def test_new_invisible_to_sampling_type_fails_on_export(self):
        self.export(lambda m: tag(m.add_arc((3, 4), 5, 0, 90), "new-arc"))
        with self.assertRaisesRegex(sampling.SamplingError, "counts"):
            self.verify()

    def test_same_count_unsampled_member_replaced_by_new_type(self):
        def change(model):
            model.delete_entity(model[2])
            tag(model.add_arc((3, 4), 5, 0, 90), "line-2")
        self.export(change)
        with self.assertRaisesRegex(sampling.SamplingError, "counts"):
            self.verify()

    def test_same_count_same_kind_same_id_but_replaced_handle_is_rejected(self):
        def change(model):
            model.delete_entity(model[2])
            tag(model.add_line((0, 2), (10, 2)), "line-2")
        self.export(change)
        with self.assertRaisesRegex(sampling.SamplingError, "membership"):
            self.verify()

    def test_swapped_unsampled_ids_preserve_counts_and_handles_but_must_fail(self):
        def change(model):
            tag(model[1], "line-2")
            tag(model[2], "line-1")
        self.export(change)
        with self.assertRaisesRegex(sampling.SamplingError, "membership"):
            self.verify()

    def test_previously_unedited_solid_cannot_disappear(self):
        self.export(lambda m: m.delete_entity(m[3]))
        with self.assertRaisesRegex(sampling.SamplingError, "counts"):
            self.verify()

    def test_edit_receipt_must_name_exact_first_handles_and_all_classes(self):
        self.export()
        for edits in ({}, None, {"AcDbCircle": self.edits["AcDbCircle"]},
                      self.edits | {"AcDbLine": self.plan.members[1].handle},
                      self.edits | {"AcDbText": "FFFF"}):
            with self.subTest(edits=edits), self.assertRaises(sampling.SamplingError):
                sampling.verify_readback(self.plan, self.out, edits, model_count=5)

    def test_seed_is_not_an_export_and_native_count_is_independent(self):
        with self.assertRaisesRegex(sampling.SamplingError, "separate export"):
            sampling.verify_readback(self.plan, self.seed, self.edits, model_count=5)
        self.export()
        for count in (True, 5., 4, 6):
            with self.subTest(count=count), self.assertRaisesRegex(sampling.SamplingError, "DWG count"):
                sampling.verify_readback(self.plan, self.out, self.edits, model_count=count)

    def test_each_verification_requires_the_actual_current_file(self):
        self.export()
        self.verify()
        self.out.write_bytes(b"invalid DXF")
        with self.assertRaises(sampling.SamplingError):
            self.verify()

    def test_readback_swap_during_validation_is_not_reported_as_valid(self):
        self.export()
        original = sampling.oqa._reported_edits
        def replace_during_check(model, edits):
            self.out.write_bytes(b"changed during inspection")
            return original(model, edits)
        with patch.object(sampling.oqa, "_reported_edits", side_effect=replace_during_check), \
                self.assertRaisesRegex(sampling.SamplingError, "Readback changed"):
            self.verify()
