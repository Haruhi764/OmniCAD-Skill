"""Saved-file counterexamples. Mutations edit exchange tags without re-exporting."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import ezdxf

from saturncad import capabilities, dxf, exchange, fidelity, records


EVIDENCE = Path(".local/evidence/fidelity")


def pairs(path):
    lines = path.read_text(encoding="utf8").splitlines()
    return list(zip(lines[::2], lines[1::2], strict=True))


def write_pairs(path, rows):
    with path.open("x", encoding="utf8", newline="\n") as stream:
        for code, value in rows:
            stream.write(f"{code}\n{value}\n")


def span(rows, handle):
    i = next(i for i, (code, value) in enumerate(rows)
             if int(code) == 5 and value == handle)
    start = next(n for n in range(i, -1, -1) if int(rows[n][0]) == 0)
    end = next(n for n in range(i + 1, len(rows)) if int(rows[n][0]) == 0)
    return start, end


def replace(rows, handle, code, value, occurrence=0):
    if handle.startswith("$"):
        low = next(i for i, (c, v) in enumerate(rows) if int(c) == 9 and v == handle)
        high = low + 2
    else:
        low, high = span(rows, handle)
    i = [i for i in range(low, high) if int(rows[i][0]) == code][occurrence]
    assert rows[i][1] != value
    rows[i] = (rows[i][0], value)


def swap(rows, first, second):
    a, b = span(rows, first)
    c, d = span(rows, second)
    assert a < c
    rows[a:d] = rows[c:d] + rows[b:c] + rows[a:b]


def mutation_files(root):
    """Produce one clean seed and independent variants for both implementations."""
    doc = ezdxf.new("R2018")
    doc.layers.new("FIRST")
    other = doc.layers.new("OTHER")
    ltype = doc.linetypes.new("CHECK", dxfattribs={"pattern": [4, 3, -1]})
    doc.appids.new("PROBE")
    model = doc.modelspace()
    path = model.add_lwpolyline([(1, 2, .25), (4, 3, 0), (9, 1, 0)], format="xyb",
                                dxfattribs={"layer": "FIRST", "linetype": "CHECK"})
    hatch = model.add_hatch()
    hatch.paths.add_polyline_path([(2, 1), (3, 0), (8, 2)])
    curve = model.add_open_spline([(1, 2), (2, 3), (8, 9), (10, 12)])
    note = model.add_mtext("OLD", dxfattribs={"flow_direction": 1})
    note.set_xdata("PROBE", [(1000, "preserve")])
    block = doc.blocks.new("TITLE")
    block.add_attdef("ID", (0, 0), height=2)
    border = block.add_lwpolyline([(0, 0), (1, 0), (1, 2)], close=True)
    insert = model.add_blockref("TITLE", (8, 41))
    a = insert.add_attrib("ID", "004", (8, 41))
    b = insert.add_attrib("REF", "D-01", (12, 41))
    sheet = doc.layout()
    viewport = sheet.add_viewport((30, 30), (40, 20), (4, 5), 12)
    viewport.freeze("FIRST")
    frame = sheet.add_lwpolyline([(9, 18), (20, 18), (20, 27)], close=True)
    paper_note = sheet.add_text("ISSUE A")
    seed = root / "seed.dxf"
    dxf.save_new(doc, seed)
    source = pairs(seed)
    variants = {}

    def save(name, rows, allowed=None):
        file = root / f"{name}.dxf"
        write_pairs(file, rows)
        variants[name] = file, allowed

    for name, entity, code, value, index in [
        ("vertex", path, 10, "4.125", 1),
        ("bulge", path, 42, "-0.25", 0),
        ("hatch_loop", hatch, 10, "2.5", 1),
        ("spline_control", curve, 20, "3.5", 1),
        ("linetype_dash", ltype, 49, "2.5", 0),
        ("block_vertex", border, 20, "8.0", 2),
        ("attribute", a, 1, "008", 0),
        ("frozen_layer", viewport, 331, other.dxf.handle, 0),
        ("paper_frame", frame, 10, "34.0", 1),
        ("paper_text", paper_note, 1, "ISSUE B", 0),
        ("style_font", doc.styles.get("Standard"), 3, "other.shx", 0),
        ("xdata", note, 1000, "altered", 0),
    ]:
        rows = source.copy()
        replace(rows, entity.dxf.handle, code, value, index)
        save(name, rows)
    for name, first, second in [
        ("attribute_order", a, b), ("painter_order", path, hatch),
    ]:
        rows = source.copy()
        swap(rows, first.dxf.handle, second.dxf.handle)
        save(name, rows)
    rows = source.copy()
    replace(rows, "$LTSCALE", 40, "6.0")
    save("header_scale", rows)
    rows = source.copy()
    handle = note.dxf.handle
    scope = {handle: ["mtext.content"]}
    replace(rows, handle, 1, "NEW")
    save("approved", rows, scope)
    replace(rows, handle, 1000, "altered")
    save("approved_plus_xdata", rows, scope)
    rows = source.copy()
    replace(rows, path.dxf.handle, 10, "  4.000", 1)
    save("equivalent_number", rows)
    return seed, variants


def nested_files(root):
    """Replace external solid data or embedded leader text, never re-save the seed."""
    from ezdxf.acis import api
    from ezdxf.math import Vec2
    from ezdxf.render import forms, mleader

    doc = ezdxf.new("R2018")
    model = doc.modelspace()
    leader = model.add_multileader_mtext()
    leader.set_content("ORIGINAL", char_height=2)
    leader.add_leader_line(mleader.ConnectionSide.left, Vec2.list([(1, 1), (4, 4)]))
    leader.build(Vec2(7, 8))
    api.export_dxf(model.add_3dsolid(), [api.body_from_mesh(forms.cube())])
    seed, text, solid = [root / f"{name}.dxf" for name in ("original", "leader", "solid")]
    dxf.save_new(doc, seed)

    rows = pairs(seed)
    replace(rows, leader.multileader.dxf.handle, 304, "REPLACED")
    write_pairs(text, rows)

    rows = pairs(seed)
    data = api.export_sab([api.body_from_mesh(forms.cube().scale(2, 1, 1))])
    start = next(i for i, (code, value) in enumerate(rows) if int(code) == 0 and value == "ACDSRECORD")
    size = next(i for i in range(start, len(rows)) if int(rows[i][0]) == 94)
    stop = next(i for i in range(size+1, len(rows)) if int(rows[i][0]) != 310)
    rows[size:stop] = [(" 94", str(len(data)))] + [
        ("310", data[i:i+127].hex().upper()) for i in range(0, len(data), 127)]
    write_pairs(solid, rows)
    return seed, text, solid


def solid_width(path):
    from ezdxf.acis import api
    obj = ezdxf.readfile(path).modelspace().query("3DSOLID").first
    body, = api.load_dxf(obj)
    bounds = [p.x for p in api.vertices_from_body(body)]
    return max(bounds) - min(bounds)


def embedded_fixture(version="R2018"):
    doc = ezdxf.new(version)
    block = doc.blocks.new("TITLE")
    definition = block.add_attdef("LABEL", (0, 0))
    ref = doc.modelspace().add_blockref("TITLE", (8, 6))
    attrs = [definition, ref.add_attrib("LABEL", "A", (8, 6)),
             ref.add_attrib("INHERIT", "B", (8, 10)), ref.add_attrib("UNSET", "C", (8, 14))]
    for attr, direction in zip(attrs, [1, 1, 5, None], strict=True):
        note = ezdxf.entities.MText.new(dxfattribs={"insert": attr.dxf.insert, "char_height": 2})
        note.text = r"First\P" + "长段" * 180
        if direction is not None:
            note.dxf.flow_direction = direction
        attr.set_mtext(note)
    return doc, attrs


class FileCase(unittest.TestCase):
    def setUp(self):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        folder = TemporaryDirectory(dir=EVIDENCE)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class TagMutations(FileCase):
    def test_embedded_text_direction_is_distinct_from_outer_alignment(self):
        doc, attrs = embedded_fixture()
        seed = self.root / "attributes.dxf"
        self.assertIsNone(attrs[-1].virtual_mtext_entity().dxf.get("flow_direction"))
        dxf.save_new(doc, seed)
        loaded = ezdxf.readfile(seed)
        rows = pairs(seed)
        # ezdxf sets 5 on an omitted embedded flow during export. Keep that
        # distinguishable from explicit horizontal flow and raw tag absence.
        for attr, direction in zip(attrs, [1, 1, 5, 5], strict=True):
            handle = attr.dxf.handle
            observed = loaded.entitydb[handle].virtual_mtext_entity()
            self.assertEqual(observed.dxf.get("flow_direction"), direction)
            self.assertEqual(observed.text, attr.virtual_mtext_entity().text)
            body = rows[slice(*span(rows, handle))]
            start = next(i for i, (code, _) in enumerate(body) if int(code) == 101)
            self.assertEqual([v for c, v in body[:start] if int(c) == 72], ["0"])
            self.assertEqual([v for c, v in body[start:] if int(c) == 72], [str(direction)])
        handle = attrs[-1].dxf.handle
        low, high = span(rows, handle)
        rows.pop(next(i for i in range(low, high) if int(rows[i][0]) == 72 and rows[i][1] == "5"))
        missing = self.root / "omitted.dxf"
        write_pairs(missing, rows)
        change = fidelity.compare(fidelity.snapshot(missing), fidelity.snapshot(seed))
        self.assertIn([handle, "attribute.flow_direction"], change["unexpected_fields"])
        self.assertFalse(change["observed_field_scope_clear"])
        rows = pairs(seed)
        handle = attrs[1].dxf.handle
        replace(rows, handle, 1, "SECOND LINE", -1)
        mutated = self.root / "embedded-change.dxf"
        write_pairs(mutated, rows)
        result = fidelity.compare(fidelity.snapshot(seed), fidelity.snapshot(mutated), {handle: ["attr.text"]})
        self.assertIn([handle, "attribute.mtext"], result["unexpected_fields"])
        self.assertFalse(result["observed_field_scope_clear"])

    def test_older_export_cannot_silently_flatten_embedded_text(self):
        doc, _ = embedded_fixture("R2013")
        with self.assertRaisesRegex(ValueError, "R2018"):
            dxf.save_new(doc, self.root / "old.dxf")

    def test_embedded_flow_fix_does_not_touch_column_direction_or_redraw_order(self):
        doc, attrs = embedded_fixture()
        model = doc.modelspace()
        columns = model.add_mtext_static_columns(["First", "Second"], 10, 2, 5,
                                                  {"flow_direction": 1, "rotation": 27})
        line = model.add_line((1, 2), (3, 4))
        seed, reordered = self.root / "columns.dxf", self.root / "redraw.dxf"
        dxf.save_new(doc, seed)
        self.assertFalse(columns.dxf.hasattr("text_direction"))
        loaded = ezdxf.readfile(seed)
        result = loaded.entitydb[columns.dxf.handle]
        self.assertTrue(result.has_columns)
        self.assertAlmostEqual(result.get_rotation(), 27)
        self.assertEqual(result.dxf.get("flow_direction"), 1)
        self.assertEqual(loaded.entitydb[attrs[0].dxf.handle].virtual_mtext_entity().dxf.flow_direction, 1)
        model.set_redraw_order([(columns.dxf.handle, line.dxf.handle), (line.dxf.handle, columns.dxf.handle)])
        dxf.save_new(doc, reordered)
        report = fidelity.compare(fidelity.snapshot(seed), fidelity.snapshot(reordered))
        self.assertTrue(report["redraw_order_changed"])
        self.assertFalse(report["observed_field_scope_clear"])

    def test_external_binary_geometry_and_multileader_text(self):
        seed, text, solid = nested_files(self.root)
        baseline = fidelity.snapshot(seed)
        self.assertEqual((solid_width(seed), solid_width(solid)), (1, 2))
        result = fidelity.compare(baseline, fidelity.snapshot(solid))
        self.assertFalse(result["observed_field_scope_clear"])
        self.assertEqual(result["changes_by_handle"], {})
        key, = result["unresolved_tag_drift"]
        self.assertTrue(key.startswith("ACDSDATA:ACDSRECORD:ref-"))
        self.assertIn(310, result["unresolved_group_codes"][key])
        result = fidelity.compare(baseline, fidelity.snapshot(text))
        self.assertFalse(result["observed_field_scope_clear"])
        self.assertIn("mleader.content", result["unexpected_fields"][0])

    def test_independent_mutations_include_nested_graphics_and_order(self):
        seed, variants = mutation_files(self.root)
        original = fidelity.snapshot(seed)
        for name, (file, scope) in variants.items():
            with self.subTest(case=name):
                check = ezdxf.readfile(file).audit()
                self.assertFalse(check.errors or check.fixes)
                report = fidelity.compare(original, fidelity.snapshot(file), scope)
                self.assertEqual(report["observed_field_scope_clear"],
                                 name in {"approved", "equivalent_number"}, report)
                self.assertTrue(report["human_review_required"])
                if name.endswith("_order"):
                    self.assertTrue(report["entity_order_changed"])
                elif name == "header_scale":
                    self.assertIn("$LTSCALE", report["header_changes"])
                else:
                    self.assertTrue(report["raw_tag_drift"])
                if name == "hatch_loop":
                    self.assertIn("hatch.boundaries", report["unexpected_fields"][0])

    def test_reopened_dimension_blocks_ignore_only_ephemeral_handles_and_save_metadata(self):
        job = json.loads(Path("examples/bracket.json").read_text(encoding="utf8"))
        seed, copy = self.root / "bracket.dxf", self.root / "reopened.dxf"
        dxf.save_new(dxf.build(job), seed)
        dxf.save_new(ezdxf.readfile(seed), copy)
        report = fidelity.compare(fidelity.snapshot(seed), fidelity.snapshot(copy))
        self.assertTrue(report["observed_field_scope_clear"], report)
        self.assertEqual(report["added"] + report["removed"], [])
        self.assertTrue(report["human_review_required"])

    def test_authorized_chunked_mtext_preserves_explicit_flow_and_other_tags(self):
        doc = ezdxf.new("R2018")
        note = doc.modelspace().add_mtext("old", dxfattribs={"flow_direction": 1})
        seed, saved = self.root / "short.dxf", self.root / "long.dxf"
        dxf.save_new(doc, seed)
        note.text = r"{\fArial|b1;SECTION}\P" + "长段" * 280
        dxf.save_new(doc, saved)
        handle = note.dxf.handle
        scope = {handle: ["mtext.content"]}
        baseline = fidelity.snapshot(seed)
        result = fidelity.compare(baseline, fidelity.snapshot(saved), scope)
        self.assertTrue(result["observed_field_scope_clear"], result)
        rows = pairs(saved)
        replace(rows, handle, 72, "5")
        other = self.root / "inherited.dxf"
        write_pairs(other, rows)
        result = fidelity.compare(baseline, fidelity.snapshot(other), scope)
        self.assertEqual(result["changes_by_handle"][handle], ["attr.flow_direction", "mtext.content"])
        self.assertFalse(result["observed_field_scope_clear"])
        for bad in ([], {handle: []}, {handle: ["attr.typo"]}, {"FFFF": ["mtext.content"]}):
            with self.assertRaises(ValueError):
                fidelity.compare(baseline, baseline, bad)

    def test_binary_file_also_compares_original_vertex_data(self):
        doc = ezdxf.new("R2018")
        obj = doc.modelspace().add_lwpolyline([(0, 0), (1, 2)])
        seed, saved = self.root / "first.dxf", self.root / "last.dxf"
        doc.saveas(seed, fmt="bin")
        obj[1] = (1, 4)
        doc.saveas(saved, fmt="bin")
        result = fidelity.compare(fidelity.snapshot(seed), fidelity.snapshot(saved))
        self.assertFalse(result["observed_field_scope_clear"])
        self.assertIn([obj.dxf.handle, "vertices.xy"], result["unexpected_fields"])

    def test_builder_checkpoint_tracks_both_layout_dependencies(self):
        # Model a change under an isolated source root. Never edit a real module.
        modules = ("planning.py", "spatial.py")
        digest = records.digest
        actual = records.drawing_checkpoint({}, self.root / "drawing.dxf")
        for name in modules:
            self.assertEqual(actual["builder"][name], digest(Path(records.__file__).with_name(name)))

        def read_copy(path):
            return digest(self.root / path.name if path.name in modules else path)

        for name in modules:
            (self.root / name).write_text("# initial", encoding="utf8")
        with mock.patch.object(records, "digest", read_copy):
            checkpoint = records.drawing_checkpoint({}, self.root / "drawing.dxf")
            for name in modules:
                (self.root / name).write_text("# changed", encoding="utf8")
                updated = records.drawing_checkpoint({}, self.root / "drawing.dxf")
                self.assertNotEqual(checkpoint["builder"][name], updated["builder"][name])
                checkpoint = updated


def job_spec():
    def entity(name, kind, **kw):
        return dict(id=name, type=kind, layer="PART", source="fixture", **kw)

    entities = [
        entity("note", "text", insert=[1, 25], height=3, text="A"),
        entity("border", "polyline", points=[[0, 0], [4, 0], [4, 4]], closed=True),
    ]
    return dict(version=2, units="mm", title="Test", drawing_id="DXF-01",
                layers={"PART": {"weight": 35}}, entities=entities,
                requirements=[dict(id="Q", source="fixture", statement="Retain details",
                                   scope="required", entities=[e["id"] for e in entities])])


def vertex_ids(root):
    job = job_spec()
    doc = dxf.build(job)
    seed = root / "seed.dxf"
    raw = root / "without-ids.dxf"
    dxf.save_new(doc, raw)
    rows = pairs(raw)
    handle = dxf.indexed(doc.modelspace())["border"].dxf.handle
    start, end = span(rows, handle)
    for n in reversed(range(start, end)):
        if int(rows[n][0]) == 20:
            rows.insert(n + 1, (" 91", str(n - start)))
    write_pairs(seed, rows)
    return job, seed


def rename_note(seed):
    return {"input_sha256": records.digest(seed), "operations": [
        {"op": "set_text", "id": "note", "value": "B", "reason": "update note only"}]}


def move_job():
    job = job_spec()
    job["entities"] += [
        dict(id="line", type="line", start=[0, 10], end=[2, 10]),
        dict(id="arc", type="arc", center=[8, 11], radius=4, start_angle=27, end_angle=75),
        dict(id="circle", type="circle", center=[30, 12], radius=3),
        dict(id="rot", type="mtext", insert=[7, 40], width=20, rotation=23, height=2, text="Old"),
        dict(id="align", type="text", insert=[8, 68], height=2, rotation=37, align="CENTER", text="ABC"),
    ]
    for entity in job["entities"]:
        entity.update(layer="PART", source="fixture")
    job["requirements"][0]["entities"] = [e["id"] for e in job["entities"]]
    return job


def exchange_case(root):
    job = job_spec()
    seed = root / "exchange-input.dxf"
    out = root / "handoff"
    doc = dxf.build(job)
    doc.layout().add_text("SHEET A")
    dxf.save_new(doc, seed)
    exchange.prepare(job, seed, out, capabilities.Host("lt", 2023, "linux"))
    # A transport stub only. Never use a real DWG or claim a native round trip.
    (out / "drawing.dwg").write_bytes(b"AC1032" + bytes(512))
    return out, doc


class DeliveryTests(FileCase):
    def test_unchanged_audit_cannot_cover_exchange_file_replacement(self):
        out, _ = exchange_case(self.root)
        records.copy_new(out / "seed.dxf", out / "readback.dxf")
        audit = dxf.audit

        def change_after_read(doc, job):
            report = audit(doc, job)
            with (out / "readback.dxf").open("ab") as target:
                target.write(b"\n")
            return report

        with mock.patch.object(exchange, "audit", change_after_read):
            with self.assertRaisesRegex(ValueError, "changed during verification"):
                exchange.verify(out)

    def test_move_preserves_every_other_field_and_commits_exact_coordinates(self):
        job = move_job()
        seed, out = self.root / "seed.dxf", self.root / "revision"
        dxf.save_new(dxf.build(job), seed)
        ops = {"input_sha256": records.digest(seed), "operations": [
            dict(op="move", id=e["id"], delta=[5, -2], reason="move only") for e in job["entities"]]}
        records.revise(job, ezdxf.readfile(seed), seed, ops, out)
        result = json.loads((out / "revision.json").read_text(encoding="utf8"))
        self.assertTrue(result["fidelity"]["observed_field_scope_clear"])
        self.assertEqual(result["fidelity"]["after"], records.digest(out / "revised.dxf"))
        changed = dxf.indexed(ezdxf.readfile(out / "revised.dxf").modelspace())
        self.assertEqual(changed["arc"].dxf.start_angle, 27)
        self.assertEqual(changed["rot"].dxf.rotation, 23)
        self.assertEqual(tuple(changed["rot"].dxf.insert), (12, 38, 0))
        self.assertEqual(list(changed["border"].get_points("xy")), [(5, -2), (9, -2), (9, 2)])

    def test_approved_text_operation_does_not_cover_prior_width_change(self):
        job = job_spec()
        seed, out = self.root / "seed.dxf", self.root / "revision"
        doc = dxf.build(job)
        dxf.save_new(doc, seed)
        note = dxf.indexed(doc.modelspace())["note"]
        note.dxf.width = 1.5
        with self.assertRaisesRegex(ValueError, "Revision readback differs"):
            records.revise(job, doc, seed, rename_note(seed), out)
        self.assertFalse((out / "revised.dxf").exists())
        failure = json.loads((out / "revision-failure.json").read_text(encoding="utf8"))
        self.assertIn([note.dxf.handle, "attr.width"], failure["fidelity"]["unexpected_fields"])

    def test_move_rejects_even_small_unrequested_displacement_inside_allowed_field(self):
        job = job_spec()
        seed, out = self.root / "seed.dxf", self.root / "revision"
        doc = dxf.build(job)
        dxf.save_new(doc, seed)
        note = dxf.indexed(doc.modelspace())["note"]
        note.dxf.insert += (.00001, 0, 0)
        changes = {"input_sha256": records.digest(seed), "operations": [
            dict(op="move", id="note", delta=[2, 0], reason="move only")]}
        with self.assertRaisesRegex(ValueError, "Revision readback differs"):
            records.revise(job, doc, seed, changes, out)
        failure = json.loads((out / "revision-failure.json").read_text(encoding="utf8"))
        self.assertIn([note.dxf.handle, "attr.insert"], failure["operation_mismatches"])
        self.assertFalse((out / "revised.dxf").exists())

    def test_bracket_revision_keeps_source_and_rollback(self):
        job = json.loads(Path("examples/bracket.json").read_text(encoding="utf8"))
        seed, out = self.root / "seed.dxf", self.root / "revision"
        doc = dxf.build(job)
        dxf.save_new(doc, seed)
        changes = rename_note(seed)
        changes["operations"][0].update(id="description", value="复核意见")
        records.revise(job, doc, seed, changes, out)
        revised = ezdxf.readfile(out / "revised.dxf")
        self.assertEqual(dxf.indexed(revised.modelspace())["description"].dxf.text, "复核意见")
        self.assertEqual(records.digest(seed), changes["input_sha256"])
        records.restore(out / "baseline.dxf", changes["input_sha256"], self.root / "restored.dxf")
        self.assertEqual(seed.read_bytes(), (self.root / "restored.dxf").read_bytes())

    def test_revision_detects_vertex_id_loss_on_an_untouched_object(self):
        job, seed = vertex_ids(self.root)
        baseline = records.digest(seed)
        doc = ezdxf.readfile(seed)
        self.assertTrue(records.clean(dxf.audit(doc, job)))
        out = self.root / "revision"
        with self.assertRaisesRegex(ValueError, "Revision readback differs"):
            records.revise(job, doc, seed, rename_note(seed), out)
        self.assertFalse((out / "revised.dxf").exists())
        self.assertEqual(records.digest(seed), baseline)
        failure = json.loads((out / "revision-failure.json").read_text(encoding="utf8"))
        self.assertFalse(failure["fidelity"]["observed_field_scope_clear"])
        self.assertIn([91], failure["fidelity"]["unresolved_group_codes"].values())
        self.assertIn("vertices.ids", failure["fidelity"]["unexpected_fields"][0])

    def test_exchange_rechecks_seed_against_unmanifested_paper_text(self):
        out, doc = exchange_case(self.root)
        rows = pairs(out / "seed.dxf")
        replace(rows, doc.layout().query("TEXT").first.dxf.handle, 1, "SHEET B")
        write_pairs(out / "readback.dxf", rows)
        result = exchange.verify(out)
        self.assertTrue(records.clean(result["readback"]))
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["native_verified"])
        self.assertFalse(result["fidelity"]["observed_field_scope_clear"])

    def test_equal_exchange_stays_pending(self):
        out, _ = exchange_case(self.root)
        records.copy_new(out / "seed.dxf", out / "readback.dxf")
        result = exchange.verify(out)
        self.assertEqual(result["status"], "awaiting_native_review")
        self.assertTrue(result["fidelity"]["observed_field_scope_clear"])
        self.assertFalse(result["native_verified"])
