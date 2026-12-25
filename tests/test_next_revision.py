"""Revision boundaries using independent, on-disk SaturnCAD drawings."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import ezdxf

from saturncad import dxf, records, semantics


EVIDENCE = Path(".local/evidence/revision")


def entity(key, kind, **data):
    return dict(id=key, type=kind, layer="PART", source="synthetic", **data)


def drawing(*entities, units="mm"):
    return dict(version=2, units=units, title="Revision", drawing_id="REV-01",
                layers={"PART": {"weight": 35}}, entities=list(entities),
                requirements=[dict(id="Q", scope="required", source="fixture",
                                   statement="Keep approved objects", entities=[e["id"] for e in entities])])


def note():
    return entity("label", "text", insert=[5, 30], height=2, text="A")


def edge():
    return entity("edge", "line", start=[0, 0], end=[20, 0])


def leader(tip=(7, 0)):
    return entity("arrow", "leader", points=[list(tip), [28, 16], [35, 16]])


def multiple():
    return entity("multi", "mleader", text="Notice", height=2, arrow_size=1,
                  insert=[40, 25], leader_type="spline", leaders=[
                      dict(side="left", points=[[2, 10], [13, 13]]),
                      dict(side="right", points=[[12, 0], [52, 9]])])


def row():
    return [entity("hole"+str(i), "circle", center=[i*10, 0], radius=2) for i in range(5)]


def move(key="edge", delta=(0, 4)):
    return dict(op="move", id=key, delta=list(delta), reason="translate")


def replace(value="B"):
    return dict(op="set_text", id="label", value=value, reason="edit label")


def request(path, *operations):
    return {"input_sha256": records.digest(path), "operations": list(operations)}


def save(root, job, hook=None):
    doc = dxf.build(job)
    if hook:
        hook(doc, dxf.indexed(doc.modelspace()))
    seed = root / "seed.dxf"
    dxf.save_new(doc, seed)
    return seed, ezdxf.readfile(seed)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


class RevisionCase(unittest.TestCase):
    def setUp(self):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        tmp = TemporaryDirectory(dir=EVIDENCE)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"

    def check_failed(self, seed, ops):
        self.assertEqual(records.digest(seed), ops["input_sha256"])
        for name in ("revised.dxf", "job.json", "revision.json"):
            self.assertFalse((self.out / name).exists(), name)
        self.assertEqual((self.out / "baseline.dxf").read_bytes(), seed.read_bytes())
        return read(self.out / "revision-failure.json")


class RelatedObjects(RevisionCase):
    def test_same_handle_cannot_mask_a_tip_changing_from_center_to_rim(self):
        job = drawing(entity("edge", "circle", center=[0, 0], radius=4), leader((0, 0)))
        seed, doc = save(self.root, job)
        ops = request(seed, move())
        with self.assertRaisesRegex(ValueError, "leader"):
            records.revise(job, doc, seed, ops, self.out)
        review = self.check_failed(seed, ops)["impact"]
        self.assertEqual(review["lost_leader_contacts"][0]["location"], "center")
        self.assertEqual(review["new_leader_contacts"][0]["location"], "rim")

    def test_unparsed_dimassoc_references_are_read_from_the_original_file(self):
        job = drawing(edge())
        for code in (331, 332):
            root = self.root / str(code)
            root.mkdir()
            seed, doc = save(root, job)
            handle = dxf.indexed(doc.modelspace())["edge"].dxf.handle
            # This is only a wire-level reference fixture. It does not model
            # a functional native dimension, a viewport transform or REGEN.
            data = seed.read_text(encoding="utf8")
            at = data.rindex("  0\nENDSEC")
            record = (f"  0\nDIMASSOC\n  5\nFA10\n330\n{doc.rootdict.dxf.handle}\n"
                      f"100\nAcDbDimAssoc\n 90\n1\n  1\nAcDbOsnapPointRef\n 72\n1\n{code}\n{handle}\n")
            seed.write_text(data[:at] + record + data[at:], encoding="utf8")
            with self.assertRaisesRegex(ValueError, "explicit DXF") as err:
                records.revise(job, ezdxf.readfile(seed), seed, request(seed, move()), root / "out")
            ref, = err.exception.impact["references"]
            self.assertEqual((ref["reference_handle"], ref["field"]), ("FA10", f"DIMASSOC.{code}"))
            self.assertFalse(err.exception.impact["association_verified"])
            self.assertFalse((root / "out").exists())

    def test_associative_hatch_source_is_not_detached(self):
        ring = [[0, 0], [10, 0], [10, 8], [0, 8]]
        job = drawing(entity("edge", "polyline", points=ring, closed=True),
                      entity("fill", "pattern_hatch", pattern="SOLID", rings=[ring]))

        def bind(doc, objects):
            fill = objects["fill"]
            fill.associate(fill.paths[0], [objects["edge"]])

        seed, doc = save(self.root, job, bind)
        with self.assertRaisesRegex(ValueError, "explicit DXF") as err:
            records.revise(job, doc, seed, request(seed, move()), self.out)
        self.assertIn("HATCH.source_boundary_objects", [r["field"] for r in err.exception.impact["references"]])
        self.assertFalse(self.out.exists())

    def test_new_contact_is_evidence_not_an_existing_binding(self):
        job = drawing(edge(), leader((9, 4)))
        seed, doc = save(self.root, job)
        records.revise(job, doc, seed, request(seed, move()), self.out)
        review = read(self.out / "revision.json")["impact"]
        self.assertEqual(review["leader_contacts"], [])
        self.assertEqual(review["new_leader_contacts"][0]["target"], "edge")
        self.assertFalse(review["association_verified"])
        self.assertTrue(review["requires_review"])

    def test_unmatched_dimension_does_not_make_a_geometric_move_safe(self):
        job = drawing(edge(), entity("other", "linear_dimension", start=[100, 80], end=[120, 80],
                                     base=[100, 90], expected=20))
        seed, doc = save(self.root, job)
        with self.assertRaisesRegex(ValueError, "dimension remapping") as err:
            records.revise(job, doc, seed, request(seed, move()), self.out)
        self.assertEqual(err.exception.impact["before"]["direct_dimensions"], [])
        self.assertFalse(self.out.exists())

    def test_linked_mtext_can_change_words_but_must_not_be_detached(self):
        job = drawing(entity("label", "mtext", insert=[35, 16], text="A", width=20, height=3), leader())

        def link(doc, objects):
            objects["arrow"].dxf.annotation_type = 0
            objects["arrow"].dxf.annotation_handle = objects["label"].dxf.handle

        seed, doc = save(self.root, job, link)
        with self.assertRaisesRegex(ValueError, "explicit DXF") as err:
            records.revise(job, doc, seed, request(seed, move("label")), self.out)
        ref, = err.exception.impact["references"]
        self.assertEqual(ref["field"], "LEADER.annotation_handle")
        self.assertFalse(self.out.exists())
        records.revise(job, doc, seed, request(seed, replace(r"New\PLabel")), self.out)
        receipt = read(self.out / "revision.json")
        self.assertEqual(receipt["impact"]["references"], [ref])
        self.assertTrue(receipt["fidelity"]["observed_field_scope_clear"])
        self.assertEqual(receipt["scope_diff"], ["Model:label"])
        saved = dxf.indexed(ezdxf.readfile(self.out / "revised.dxf").modelspace())
        self.assertEqual(saved["arrow"].dxf.annotation_handle, saved["label"].dxf.handle)

    def test_unbound_leader_landing_is_only_a_spatial_candidate(self):
        label = note()
        label["insert"] = [35, 16]
        job = drawing(label, leader())
        seed, doc = save(self.root, job)
        ops = request(seed, move("label"))
        with self.assertRaisesRegex(ValueError, "leader"):
            records.revise(job, doc, seed, ops, self.out)
        review = self.check_failed(seed, ops)["impact"]
        self.assertFalse(review["references"])
        self.assertTrue(review["lost_leader_contacts"][0]["landing"])
        self.assertFalse(review["association_verified"])

    def test_bulge_true_arc_not_its_chord_and_actual_arc_sweep(self):
        bulge = entity("edge", "polyline", points=[[0, 0, 1], [10, 0]])
        arc = entity("edge", "arc", center=[5, 0], radius=5, start_angle=0, end_angle=180)
        for n, (geom, tip, blocked) in enumerate([
            (bulge, [5, -5], True), (bulge, [5, 0], False),
            (arc, [5, 5], True), (arc, [5, -5], False),
        ]):
            with self.subTest(tip=tip, type=geom["type"]):
                root = self.root / str(n)
                root.mkdir()
                job = drawing(geom, leader(tip))
                seed, doc = save(root, job)
                if blocked:
                    with self.assertRaisesRegex(ValueError, "leader"):
                        records.revise(job, doc, seed, request(seed, move()), root / "out")
                else:
                    records.revise(job, doc, seed, request(seed, move()), root / "out")
                    self.assertFalse(read(root / "out/revision.json")["impact"]["leader_contacts"])

    def test_model_units_control_tip_tolerance_and_knees_are_ignored(self):
        for n, (offset, blocked) in enumerate([(.0002, True), (.0006, False)]):
            root = self.root / str(n)
            root.mkdir()
            annotation = leader([10, offset])
            annotation["points"][1] = [12, 0]
            job = drawing(edge(), annotation, units="in")
            seed, doc = save(root, job)
            if blocked:
                with self.assertRaisesRegex(ValueError, "leader"):
                    records.revise(job, doc, seed, request(seed, move()), root / "out")
            else:
                records.revise(job, doc, seed, request(seed, move()), root / "out")
                self.assertFalse(read(root / "out/revision.json")["impact"]["leader_contacts"])

    def test_unchanged_inferred_membership_does_not_hide_changed_pitch(self):
        job = drawing(*row())
        seed, doc = save(self.root, job)
        ops = request(seed, *(move("hole"+str(i), (i, 0)) for i in range(1, 5)))
        records.revise(job, doc, seed, ops, self.out)
        impact = read(self.out / "revision.json")["impact"]
        change, = impact["relative_moves"]
        self.assertEqual(change["before"]["pitch_mm"], [10, 0])
        self.assertEqual(change["after"]["pitch_mm"], [11, 0])
        self.assertTrue(impact["requires_review"])
        self.assertEqual(impact["review_requirements"], ["Q"])

    def test_dimension_rule_is_never_relaxed_by_inference(self):
        job = drawing(edge(), entity("dimension", "aligned_dimension", start=[0, 0],
                                     end=[20, 0], base=[0, 10], expected=20))
        seed, doc = save(self.root, job)
        with self.assertRaisesRegex(ValueError, "dimension remapping") as err:
            records.revise(job, doc, seed, request(seed, move()), self.out)
        self.assertFalse(self.out.exists())
        dim = dxf.indexed(doc.modelspace())["dimension"].dxf.handle
        self.assertIn(dim, err.exception.impact["before"]["direct_dimensions"])

    def test_tip_on_line_interior_is_a_candidate_not_an_object_link(self):
        job = drawing(edge(), leader())
        seed, doc = save(self.root, job)
        ops = request(seed, move())
        with self.assertRaisesRegex(ValueError, "leader"):
            records.revise(job, doc, seed, ops, self.out)
        failure = self.check_failed(seed, ops)
        self.assertEqual(failure["impact"]["lost_leader_contacts"][0]["target"], "edge")
        self.assertFalse(failure["impact"]["association_verified"])

    def test_second_multileader_branch_is_checked(self):
        job = drawing(edge(), multiple())
        seed, doc = save(self.root, job)
        ops = request(seed, move())
        with self.assertRaisesRegex(ValueError, "leader"):
            records.revise(job, doc, seed, ops, self.out)
        lost, = self.check_failed(seed, ops)["impact"]["lost_leader_contacts"]
        self.assertEqual(lost["leader"], "multi")
        self.assertEqual(lost["point"], [12, 0])

    def test_pattern_break_is_reported_from_the_original_membership(self):
        job = drawing(*row())
        seed, doc = save(self.root, job)
        ops = request(seed, move("hole1"))
        with self.assertRaisesRegex(ValueError, "feature"):
            records.revise(job, doc, seed, ops, self.out)
        review = self.check_failed(seed, ops)["impact"]
        old = semantics.infer_features(ezdxf.readfile(seed))
        h = dxf.indexed(doc.modelspace())["hole1"].dxf.handle
        self.assertEqual(review["before"], semantics.impact_for(old, h))
        self.assertEqual(review["lost_features"][0]["kind"], "hole_array")
        self.assertFalse(review["association_verified"])

    def test_rigid_translation_of_pattern_and_unrelated_leader_is_allowed(self):
        job = drawing(*row(), leader((60, 70)))
        seed, doc = save(self.root, job)
        ops = request(seed, *(move("hole"+str(i)) for i in range(5)))
        records.revise(job, doc, seed, ops, self.out)
        report = read(self.out / "revision.json")
        self.assertEqual(report["impact"]["lost_features"], [])
        self.assertTrue(report["impact"]["requires_review"])
        self.assertEqual(report["impact"]["before"]["feature_ids"], report["impact"]["after"]["feature_ids"])
        self.assertEqual(records.digest(self.out / "revised.dxf"), report["revised_sha256"])
        self.assertEqual(records.digest(self.out / "job.json"), report["job_sha256"])


class Transaction(RevisionCase):
    def test_field_dictionary_prevents_a_cache_only_text_edit(self):
        job = drawing(note())

        def field(doc, ids):
            ids["label"].new_extension_dict().add_dictionary("ACAD_FIELD")

        seed, doc = save(self.root, job, field)
        with self.assertRaisesRegex(ValueError, "dynamic text field"):
            records.revise(job, doc, seed, request(seed, replace()), self.out)
        self.assertFalse(self.out.exists())

    def test_nonzero_sub_resolution_move_is_never_recorded_as_delivery(self):
        job = drawing(entity("edge", "circle", center=[1e15, 0], radius=3))
        seed, doc = save(self.root, job)
        ops = request(seed, move("edge", (.001, 0)))
        with self.assertRaisesRegex(ValueError, "Revision readback differs"):
            records.revise(job, doc, seed, ops, self.out)
        failure = self.check_failed(seed, ops)
        self.assertIn("attr.center", failure["operation_mismatches"][0])
        self.assertEqual(failure["scope_diff"], [])

    def test_metadata_is_read_back_and_cannot_claim_a_different_job(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        ops, write = request(seed, replace()), records.write_json

        def altered(path, payload):
            if path.name == "job.json":
                payload = dict(payload, title="unapproved")
            write(path, payload)

        with mock.patch.object(records, "write_json", altered):
            with self.assertRaisesRegex(ValueError, "metadata readback"):
                records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(self.check_failed(seed, ops)["stage"], "metadata")

    def test_save_interruption_retains_backup_and_never_delivers(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        ops = request(seed, replace())

        def interrupted(work, path):
            path.write_bytes(b"0\nSECTION\n")
            raise OSError("simulated writer interruption")

        with mock.patch.object(dxf, "save_new", interrupted):
            with self.assertRaisesRegex(OSError, "writer interruption"):
                records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(self.check_failed(seed, ops)["stage"], "save")
        restored = self.root / "rollback.dxf"
        records.restore(self.out / "baseline.dxf", ops["input_sha256"], restored)
        self.assertEqual(restored.read_bytes(), seed.read_bytes())

    def test_preexisting_wrong_file_is_checked_even_when_approved_text_would_hide_it(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        body = seed.read_bytes()
        # Locate the actual group 1, leaving handles and all setup unchanged.
        key = b"  1\nA\n"
        self.assertEqual(body.count(key), 1)
        seed.write_bytes(body.replace(key, b"  1\nX\n"))
        ops = request(seed, replace())
        with self.assertRaisesRegex(ValueError, "Baseline failed preflight"):
            records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(records.digest(seed), ops["input_sha256"])
        self.assertFalse(self.out.exists())

    def test_post_save_xdata_in_same_record_never_hides_in_authorized_text(self):
        job = drawing(note())

        def tag(doc, objects):
            doc.appids.new("CHECK")
            objects["label"].set_xdata("CHECK", [(1000, "same-handle")])

        seed, doc = save(self.root, job, tag)
        ops = request(seed, replace())
        original = dxf.save_new

        def tamper(work, path):
            original(work, path)
            data = path.read_bytes()
            self.assertEqual(data.count(b"same-handle"), 1)
            path.write_bytes(data.replace(b"same-handle", b"unapproved"))

        with mock.patch.object(dxf, "save_new", tamper):
            with self.assertRaisesRegex(ValueError, "Revision readback differs"):
                records.revise(job, doc, seed, ops, self.out)
        failure = self.check_failed(seed, ops)
        self.assertEqual(failure["stage"], "readback")
        self.assertIn([1000], failure["fidelity"]["unresolved_group_codes"].values())
        self.assertFalse(failure["fidelity"]["observed_field_scope_clear"])
        self.assertEqual(dxf.indexed(doc.modelspace())["label"].dxf.text, "A")

    def test_extra_width_is_never_hidden_by_a_permitted_text_edit(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        obj = dxf.indexed(doc.modelspace())["label"]
        obj.dxf.width = 1.5
        ops = request(seed, replace())
        with self.assertRaisesRegex(ValueError, "Revision readback differs"):
            records.revise(job, doc, seed, ops, self.out)
        evidence = self.check_failed(seed, ops)["fidelity"]
        self.assertIn([obj.dxf.handle, "attr.width"], evidence["unexpected_fields"])
        self.assertEqual(obj.dxf.text, "A")

    def test_text_scope_protects_inline_styles_fields_and_non_text_arguments(self):
        job = drawing(entity("label", "mtext", insert=[4, 5], text=r"{\C1;A} Old", height=2, width=40))
        seed, doc = save(self.root, job)
        for op in [replace(r"{\C3;B} New"), replace(r"{\C1;B New}"), replace(r"{\C1;B} \S1/2;"),
                   replace(r"{\C1;B} %<FIELD>%"), dict(replace(), delta=[0, 4])]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                records.revise(job, doc, seed, request(seed, op), self.out)
            self.assertFalse(self.out.exists())
        ops = request(seed, replace(r"{\C1;B} New\PSecond"))
        records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(read(self.out / "revision.json")["scope_diff"], ["Model:label"])
        self.assertEqual(dxf.indexed(doc.modelspace())["label"].text, job["entities"][0]["text"])

    def test_lost_horizontal_flow_of_another_mtext_retains_failure_evidence(self):
        job = drawing(note(), entity("other", "mtext", insert=[0, 70], text="Other", width=25, height=3))

        def explicit(doc, objects):
            objects["other"].dxf.flow_direction = 1

        seed, doc = save(self.root, job, explicit)
        ops = request(seed, replace())
        with mock.patch.object(dxf, "write_preserving_mtext", lambda work, stream: work.write(stream)):
            with self.assertRaisesRegex(ValueError, "Revision readback differs"):
                records.revise(job, doc, seed, ops, self.out)
        failure = self.check_failed(seed, ops)
        self.assertIn("Model:other", failure["serialization_changes"])
        self.assertTrue((self.out / "revision-candidate.dxf").is_file())

    def test_source_and_candidate_are_rechecked_after_metadata_writes(self):
        job = drawing(note())
        for part in ("input", "baseline.dxf", "revision-candidate.dxf"):
            with self.subTest(part=part):
                root = self.root / part
                root.mkdir()
                seed, doc = save(root, job)
                out, ops, write = root / "out", request(seed, replace()), records.write_json

                def append_after_verification(path, data):
                    write(path, data)
                    if path.name == "revision.json":
                        target = seed if part == "input" else out / part
                        with target.open("ab") as stream:
                            stream.write(b"\n")

                with mock.patch.object(records, "write_json", append_after_verification):
                    with self.assertRaisesRegex(ValueError, "changed during"):
                        records.revise(job, doc, seed, ops, out)
                self.assertEqual(read(out / "revision-failure.json")["stage"], "publish")
                for name in ("job.json", "revision.json", "revised.dxf"):
                    self.assertFalse((out / name).exists())
                if part != "input":
                    self.assertEqual(records.digest(seed), ops["input_sha256"])
                else:
                    self.assertEqual(records.digest(out / "baseline.dxf"), ops["input_sha256"])

    def test_racing_destination_is_not_replaced_or_deleted(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        ops, write = request(seed, replace()), records.write_json
        target = self.out / "revised.dxf"

        def competing_writer(path, payload):
            write(path, payload)
            if path.name == "revision.json":
                target.write_bytes(b"other writer")

        with mock.patch.object(records, "write_json", competing_writer):
            with self.assertRaises(FileExistsError):
                records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(target.read_bytes(), b"other writer")
        self.assertFalse((self.out / "revision.json").exists())
        self.assertFalse((self.out / "job.json").exists())
        self.assertEqual(records.digest(seed), ops["input_sha256"])

    def test_silent_short_restore_and_racing_file_never_replace_data(self):
        seed, _ = save(self.root, drawing(note()))
        fp = records.digest(seed)
        target = self.root / "restored.dxf"
        with mock.patch.object(records.shutil, "copyfileobj", lambda src, dst: dst.write(src.read(31))):
            with self.assertRaises(ValueError):
                records.restore(seed, fp, target)
        self.assertFalse(target.exists())
        copy = records.copy_new

        def competing_writer(src, dst):
            copy(src, dst)
            target.write_bytes(b"prior content")

        with mock.patch.object(records, "copy_new", competing_writer):
            with self.assertRaises(FileExistsError):
                records.restore(seed, fp, target)
        self.assertEqual(target.read_bytes(), b"prior content")
        with self.assertRaises(FileExistsError):
            records.restore(seed, fp, seed)
        self.assertEqual(records.digest(seed), fp)

    def test_bracket_text_edit_preserves_existing_revision_and_restore_workflow(self):
        job = read(Path("examples/bracket.json"))
        doc = dxf.build(job)
        seed = self.root / "original.dxf"
        dxf.save_new(doc, seed)
        ops = request(seed, dict(replace("复核修订"), id="description"))
        initial = deepcopy((job, ops))
        records.revise(job, doc, seed, ops, self.out)
        receipt = read(self.out / "revision.json")
        self.assertEqual(receipt["scope_diff"], ["Model:description"])
        self.assertEqual(receipt["baseline_manifest_sha256"], records.specification_digest(job))
        self.assertTrue(receipt["human_review_required"])
        self.assertTrue(records.clean(dxf.audit(ezdxf.readfile(self.out / "revised.dxf"),
                                                read(self.out / "job.json"))))
        self.assertEqual(initial, (job, ops))
        self.assertNotEqual(dxf.indexed(doc.modelspace())["description"].dxf.text, "复核修订")
        restored = self.root / "rollback.dxf"
        records.restore(self.out / "baseline.dxf", ops["input_sha256"], restored)
        self.assertEqual(seed.read_bytes(), restored.read_bytes())
        with self.assertRaises(FileExistsError):
            records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(receipt, read(self.out / "revision.json"))

    def test_later_failure_does_not_modify_callers_document(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        ops = request(seed, replace(), replace("C"))
        before = deepcopy((job, ops))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            records.revise(job, doc, seed, ops, self.out)
        self.assertEqual((job, ops), before)
        self.assertEqual(dxf.indexed(doc.modelspace())["label"].dxf.text, "A")
        self.assertFalse(self.out.exists())

    def test_metadata_write_failure_cannot_publish_or_change_caller(self):
        job = drawing(note())
        seed, doc = save(self.root, job)
        ops = request(seed, replace())
        write = records.write_json

        def fail(path, payload):
            if path.name == "revision.json":
                path.write_bytes(b"{")
                raise OSError("simulated full volume")
            write(path, payload)

        with mock.patch.object(records, "write_json", fail):
            with self.assertRaisesRegex(OSError, "full volume"):
                records.revise(job, doc, seed, ops, self.out)
        self.assertEqual(self.check_failed(seed, ops)["stage"], "metadata")
        self.assertEqual(dxf.indexed(doc.modelspace())["label"].dxf.text, "A")

    def test_partial_restore_never_occupies_destination(self):
        seed, _ = save(self.root, drawing(note()))
        fingerprint = records.digest(seed)
        restored = self.root / "restore.dxf"

        def partial(src, dst):
            dst.write(src.read(31))
            raise OSError("interrupted copy")

        with mock.patch.object(records.shutil, "copyfileobj", partial):
            with self.assertRaisesRegex(OSError, "interrupted"):
                records.restore(seed, fingerprint, restored)
        self.assertFalse(restored.exists())
        records.restore(seed, fingerprint, restored)
        self.assertEqual(restored.read_bytes(), seed.read_bytes())
        with self.assertRaises(FileExistsError):
            records.restore(seed, fingerprint, restored)
