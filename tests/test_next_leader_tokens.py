"""Offline DXF record fixtures. No archived CAD installation or input drawing required."""
import configparser
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

# Keep this focused run independent of local user settings, fonts and cache files.
with (patch.object(configparser.ConfigParser, "read", return_value=[]),
      patch.object(Path, "expanduser", return_value=Path.cwd()),
      patch.object(Path, "exists", lambda p: p.name == "font_manager_cache.json"),
      patch.object(Path, "read_text", return_value='{"version":2,"font-faces":[]}')):
    import ezdxf
    from ezdxf.colors import BY_BLOCK_RAW_VALUE as BLOCK, BY_LAYER_RAW_VALUE as LAYER
    from ezdxf.colors import encode_raw_color
    from saturncad import dxf, fidelity, fidelity_tags, leader_tokens, records


ROOT = Path(".local/evidence/leader-tokens")
BRANCH = "mleader.branch_colors"
TEXT = "mleader.context_color"
RED = encode_raw_color(1)
BLUE = encode_raw_color(5)


def job(leader_type="straight"):
    return {"version": 2, "units": "mm", "title": "Leader", "drawing_id": "TEST-01",
            "layers": {"PART": {"weight": 35, "color": 3}},
            "entities": [{"id": "callout", "layer": "PART", "source": "synthetic", "type": "mleader",
                          "text": "NOTE", "height": 2, "arrow_size": 1, "insert": [40, 25],
                          "leader_type": leader_type,
                          "leaders": [{"side": "left", "points": [[4, 10], [12, 15]]},
                                      {"side": "left", "points": [[5, 21], [14, 19]]},
                                      {"side": "right", "points": [[82, 13], [72, 19]]}]}],
            "requirements": [{"id": "Q", "scope": "required", "source": "fixture",
                              "statement": "Keep callout", "entities": ["callout"]}]}


def row(first=BLOCK, second=None):
    tags = [(0, "MULTILEADER"), (5, "A4"), (100, "AcDbEntity"), (8, "PART"),
            (100, "AcDbMLeader"), (300, "CONTEXT_DATA{"), (290, 1),
            (304, "LEADER_LINE{"), (90, str(LAYER)), (91, -939524096), (92, "  0"),
            (296, 0), (302, "LEADER{"), (90, " 7")]
    for index, color in enumerate((first, second)):
        tags.extend([(304, "LEADER_LINE{"), (10, 2.0), (20, 3.0), (90, 0),
                     (90, 1), (91, index)])
        if color is not None:
            tags.append((92, color))
        tags.append((305, "}"))
    return tags + [(303, "}"), (301, "}"), (90, 2147483647), (91, BLOCK), (92, BLOCK),
                   (93, RED), (302, "LEADER{"), (1001, "SATURNCAD"), (1000, "LEADER_LINE{")]


def tokens(data):
    return leader_tokens.leader_fields(data)


def branches(data):
    return tokens(data)[BRANCH]


class NestedTokens(unittest.TestCase):
    def test_roles_not_ordinal_slices_of_all_92(self):
        data = row("  "+str(RED), 0)
        result = tokens(iter(data))
        self.assertEqual(result[TEXT], LAYER)
        self.assertEqual(result["mleader.background_color"], -939524096)
        self.assertEqual(result["mleader.background_transparency"], 0)
        self.assertIsNone(result["mleader.context_block_color"])
        self.assertEqual(result[BRANCH], [{"index": 7, "lines": [{"index": 0, "color": RED},
                                                                 {"index": 1, "color": 0}]}])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_nested_and_outer_colours_are_independent(self):
        a = row()
        b = [(k, v) for k, v in a if k != 92 or v == BLOCK]
        self.assertNotEqual(tokens(a), tokens(b))
        self.assertIsNone(tokens(b)["mleader.background_transparency"])
        self.assertEqual(branches(a), branches(b))
        b[b.index((301, "}"))+1:] = [(90, 9), (91, RED), (92, BLUE)]
        self.assertEqual(branches(a), branches(b))
        self.assertEqual(tokens(b)[TEXT], LAYER)

    def test_block_content_and_mleader_alias(self):
        data = [(0, "MLEADER"), (100, "AcDbMLeader"), (300, "CONTEXT_DATA{"),
                (290, 0), (296, 1), (341, "20"), (93, BLUE), (301, "}"), (93, BLOCK)]
        f = fidelity_tags._collections("MLEADER", data)
        self.assertIsNone(f[TEXT])
        self.assertEqual(f["mleader.context_block_color"], BLUE)
        self.assertEqual(f[BRANCH], [])

    def test_application_payload_and_xdata_are_not_leader_scopes(self):
        a = row()
        i = a.index((305, "}"))
        extra = [(102, "{PRIVATE"), (92, RED), (305, "}"), (102, "}")]
        self.assertEqual(tokens(a), tokens(a[:i]+extra+a[i:]+[(1000, "CONTEXT_DATA{")]))
        self.assertEqual(tokens(a), tokens(extra+a))

    def test_same_flat_colour_list_different_owner(self):
        for colour in (RED, BLOCK, LAYER, 0):
            a, b = row(colour, None), row(None, colour)
            self.assertEqual([v for c, v in a if c == 92], [v for c, v in b if c == 92])
            self.assertNotEqual(branches(a), branches(b))
            self.assertIsNone(branches(b)[0]["lines"][0]["color"])

    def test_missing_indices_do_not_collapse_to_zero(self):
        a = row()
        b = a.copy()
        b.remove((91, 0))
        b.remove((90, " 7"))
        self.assertNotEqual(branches(a), branches(b))
        self.assertIsNone(branches(b)[0]["index"])
        self.assertIsNone(branches(b)[0]["lines"][0]["index"])

    def test_reject_duplicates_in_same_scope(self):
        for tag in ((90, str(LAYER)), (90, " 7"), (91, 0), (92, "  0"), (92, BLOCK)):
            with self.subTest(tag=tag):
                data = row()
                data.insert(data.index(tag), tag)
                with self.assertRaises(ValueError):
                    tokens(data)
        a = row()
        a[a.index((91, 1))] = (91, 0)
        with self.assertRaisesRegex(ValueError, "duplicate index"):
            tokens(a)
        b = row()
        i = b.index((301, "}"))
        with self.assertRaisesRegex(ValueError, "duplicate index"):
            tokens(b[:i]+[(302, "LEADER{"), (90, 7), (303, "}")]+b[i:])

    def test_outer_duplicates_and_fake_context_before_subclass(self):
        a = row()
        for tag in [(90, 1), (91, BLUE), (92, RED), (93, BLOCK), (100, "AcDbMLeader")]:
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "duplicate"):
                tokens(a[:a.index((301, "}"))+1]+[tag]+a[a.index((301, "}"))+1:])
        with self.assertRaisesRegex(ValueError, "missing"):
            tokens([t for t in a if t != (100, "AcDbMLeader")])

    def test_each_ordered_colour_assignment_is_distinct(self):
        colours = (None, 0, BLOCK, LAYER, RED, BLUE, encode_raw_color((1, 2, 3)))
        seen = {json.dumps(branches(row(a, b))) for a in colours for b in colours}
        self.assertEqual(len(seen), len(colours)**2)

    def test_nonleader_authorization_still_protects_extended_data(self):
        base = [(0, "MTEXT"), (100, "AcDbEntity"), (8, "PART"), (100, "AcDbMText")]
        def mask(text, note):
            payload = json.dumps(base+[(1, text), (1001, "SATURNCAD"), (1000, note)])
            return fidelity_tags._masked(payload, "MTEXT", ["mtext.content"])
        self.assertEqual(mask("A", "key"), mask("B", "key"))
        self.assertNotEqual(mask("A", "key"), mask("B", "other"))

    def test_reject_malformed_scopes_and_nonintegers(self):
        for code in (300, 302, 303, 305, 301):
            a = row()
            i = next(i for i, (k, v) in enumerate(a) if k == code)
            with self.subTest(code=code), self.assertRaises(ValueError):
                tokens(a[:i]+a[i+1:])
        for extra in ((300, "CONTEXT_DATA{"), (301, "}"), (303, "}"), (101, "Embedded Object"),
                      (1001, "ACAD"), (305, "X"), (100, "Other")):
            a = row()
            a.insert(a.index((305, "}")), extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                tokens(a)
        for invalid in ("NaN", "123.0", "1_2", "", 0.0, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                tokens(row(invalid))

    def test_mask_keeps_branch_even_if_only_one_92_exists(self):
        for name in ("MULTILEADER", "MLEADER"):
            a = [(k, v) for k, v in row(None, None) if k != 92 or v == BLOCK]
            b = a.copy()
            b.remove((92, BLOCK))
            b.insert(b.index((305, "}")), (92, BLOCK))
            masked = [fidelity_tags._masked(json.dumps(tags), name, ["attr.text_color"])
                      for tags in (a, b)]
            self.assertNotEqual(*masked)
            self.assertEqual(fidelity_tags._group_changes(*masked), [92])


def ascii_rows(blob):
    values = blob.decode("utf-8").splitlines()
    return [(int(k), v) for k, v in zip(values[::2], values[1::2], strict=True)]


def ascii_bytes(rows):
    return "".join(f"{k}\n{v}\n" for k, v in rows).encode("utf-8")


def set_lines(blob, colours):
    rows = ascii_rows(blob)
    changed = []
    line = -1
    active = False
    for k, v in rows:
        if (k, v) == (304, "LEADER_LINE{"):
            active, line = True, line+1
        if active and k == 92:
            continue
        if active and k == 305:
            if colours[line] is not None:
                changed.append((92, str(colours[line])))
            active = False
        changed.append((k, v))
    if line+1 != len(colours):
        raise AssertionError("fixture branch count changed")
    return ascii_bytes(changed)


class SavedDXF(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ROOT.mkdir(parents=True, exist_ok=True)
        folders = TemporaryDirectory(dir=ROOT)
        cls.addClassCleanup(folders.cleanup)
        cls.root = Path(folders.name)
        cls.seeds = {}
        for kind in ("straight", "spline"):
            doc = dxf.build(job(kind))
            stream = StringIO()
            doc.write(stream)
            cls.seeds[kind] = (stream.getvalue().encode("utf-8"), doc.modelspace().query("MULTILEADER")[0].dxf.handle)

    def snapshot(self, blob):
        path = self.root / "sample.dxf"
        path.write_bytes(blob)
        doc, snap = fidelity.read_snapshot(path)
        self.assertEqual(path.read_bytes(), blob)
        return doc, snap

    def test_generated_fixture_and_repeated_local_line_indices(self):
        for kind, (data, h) in self.seeds.items():
            doc, s = self.snapshot(data)
            self.assertTrue(records.clean(dxf.audit(doc, job(kind))))
            self.assertTrue(fidelity.compare(s, s)["observed_field_scope_clear"])
            f = s["entities"][h]
            self.assertEqual(f[TEXT], BLOCK)
            self.assertEqual([b["index"] for b in f[BRANCH]], [0, 1])
            self.assertEqual([[a["index"] for a in b["lines"]] for b in f[BRANCH]], [[0, 1], [0]])

    def test_red_swap_at_same_indices_blocks_both_checks(self):
        for kind, (data, h) in self.seeds.items():
            snapshots = []
            for pos in (0, 1):
                colours = [None, None, BLOCK]
                colours[pos] = RED
                doc, snapshot = self.snapshot(set_lines(data, colours))
                snapshots.append(snapshot)
                result = dxf.audit(doc, job(kind))
                self.assertFalse(records.clean(result))
                self.assertIn(f"mleader branch color [0][{pos}]", result["entity_errors"]["callout"])
            diff = fidelity.compare(*snapshots)
            self.assertEqual(diff["changes_by_handle"][h], [BRANCH])
            self.assertIn([h, BRANCH], diff["unexpected_fields"])
            self.assertEqual(diff["unresolved_group_codes"]["ENTITIES:MULTILEADER:"+h], [92])
            self.assertFalse(diff["observed_field_scope_clear"])

    def test_byblock_absence_between_clusters_survives_default_filling(self):
        data, h = self.seeds["straight"]
        a, left = self.snapshot(set_lines(data, [BLOCK, None, None]))
        b, right = self.snapshot(set_lines(data, [None, None, BLOCK]))
        for doc in (a, b):
            self.assertEqual([line.color for parent in doc.entitydb[h].context.leaders
                              for line in parent.lines], [BLOCK]*3)
        diff = fidelity.compare(left, right)
        self.assertEqual(diff["unexpected_fields"], [[h, BRANCH]])
        self.assertFalse(diff["observed_field_scope_clear"])
        self.assertNotEqual(left["entities"][h][BRANCH], right["entities"][h][BRANCH])
        self.assertFalse(fidelity.compare(left, right, {h: [BRANCH]})["observed_field_scope_clear"])

    def test_context_only_and_no_content_regression(self):
        data, h = self.seeds["straight"]
        rows = ascii_rows(data)
        start = rows.index((300, "CONTEXT_DATA{"))
        i = rows.index((90, str(BLOCK)), start)
        _, before = self.snapshot(data)
        rows[i] = (90, str(LAYER))
        _, after = self.snapshot(ascii_bytes(rows))
        self.assertEqual(fidelity.compare(before, after)["unexpected_fields"], [[h, TEXT]])
        rows[i] = (90, str(BLOCK))
        rows[rows.index((304, "NOTE"))] = (304, "EDIT")
        _, edit = self.snapshot(ascii_bytes(rows))
        self.assertEqual(fidelity.compare(before, edit)["unexpected_fields"], [[h, "mleader.content"]])

    def test_wrong_scope_escapes_neither_outer_allowance_nor_both_names(self):
        data, h = self.seeds["straight"]
        a = ascii_rows(set_lines(data, [None]*3))
        start = a.index((300, "CONTEXT_DATA{"))
        a.pop(a.index((92, "0"), start))
        b = a.copy()
        b.pop(b.index((92, str(BLOCK)), b.index((301, "}"))))
        b.insert(b.index((305, "}")), (92, str(BLOCK)))
        _, before = self.snapshot(ascii_bytes(a))
        doc, after = self.snapshot(ascii_bytes(b))
        self.assertIn("mleader text_color", dxf.compare(job()["entities"][0], doc.entitydb[h], 1e-7))
        for names in (["attr.text_color"], ["attr.text_color", BRANCH]):
            diff = fidelity.compare(before, after, {h: names})
            self.assertFalse(diff["observed_field_scope_clear"])
            self.assertEqual(diff["unresolved_group_codes"]["ENTITIES:MULTILEADER:"+h], [92])
        # The legacy single outer 92 allowance still works when no inner value is touched.
        a[a.index((92, str(BLOCK)), a.index((301, "}")))] = (92, str(RED))
        _, outer = self.snapshot(ascii_bytes(a))
        self.assertTrue(fidelity.compare(before, outer, {h: ["attr.text_color"]})["observed_field_scope_clear"])

    def test_moved_colour_not_hidden_by_other_numeric_drift(self):
        data, h = self.seeds["straight"]
        _, before = self.snapshot(set_lines(data, [RED, None, BLOCK]))
        b = ascii_rows(set_lines(data, [None, RED, BLOCK]))
        i = b.index((304, "LEADER_LINE{"))+1
        self.assertEqual(b[i][0], 10)
        b[i] = (10, str(float(b[i][1])+1))
        _, after = self.snapshot(ascii_bytes(b))
        result = fidelity.compare(before, after)
        self.assertEqual(set(result["changes_by_handle"][h]), {"mleader.branches", BRANCH})
        self.assertEqual(result["unresolved_group_codes"]["ENTITIES:MULTILEADER:"+h], [10, 92])

    def test_outer_colour_moved_to_wrong_subclass_is_not_authorized(self):
        data, h = self.seeds["straight"]
        a = ascii_rows(set_lines(data, [None]*3))
        a.pop(a.index((92, "0"), a.index((300, "CONTEXT_DATA{"))))
        b = a.copy()
        colour = b.pop(b.index((92, str(BLOCK)), b.index((301, "}"))))
        b.insert(b.index((100, "AcDbMLeader")), colour)
        _, before = self.snapshot(ascii_bytes(a))
        _, after = self.snapshot(ascii_bytes(b))
        result = fidelity.compare(before, after, {h: ["attr.text_color"]})
        self.assertTrue(result["raw_tag_drift"])
        self.assertFalse(result["observed_field_scope_clear"])
        self.assertEqual(result["unresolved_group_codes"]["ENTITIES:MULTILEADER:"+h], [92])

    def test_no_silent_reindexing(self):
        data, h = self.seeds["spline"]
        _, left = self.snapshot(data)
        rows = ascii_rows(data)
        i = rows.index((304, "LEADER_LINE{"))
        rows[rows.index((91, "0"), i)] = (91, "7")
        _, right = self.snapshot(ascii_bytes(rows))
        self.assertEqual(fidelity.compare(left, right)["unexpected_fields"], [[h, BRANCH]])

    def test_binary_dxf_has_identical_colour_ownership(self):
        data, h = self.seeds["straight"]
        doc, ascii_snap = self.snapshot(data)
        buf = BytesIO()
        doc.write(buf, fmt="bin")
        _, binary_snap = self.snapshot(buf.getvalue())
        for field in (TEXT, BRANCH):
            self.assertEqual(ascii_snap["entities"][h][field], binary_snap["entities"][h][field])

    def test_block_resident_leader(self):
        data, h = self.seeds["spline"]
        doc, _ = self.snapshot(data)
        entity = doc.entitydb[h]
        doc.modelspace().move_to_layout(entity, doc.blocks.new("SYMBOL"))
        buf = StringIO()
        doc.write(buf)
        first = buf.getvalue().encode("utf-8")
        _, left = self.snapshot(first)
        _, right = self.snapshot(set_lines(first, [BLOCK, None, BLOCK]))
        diff = fidelity.compare(left, right)
        self.assertIn("BLOCKS:MULTILEADER:"+h, diff["unresolved_tag_drift"])
        self.assertIn([h, BRANCH], diff["unexpected_fields"])

    def test_object_colour_guards_and_geometry_still_apply(self):
        data, h = self.seeds["straight"]
        spec = job()["entities"][0]
        for field in ("text_color", "leader_line_color"):
            doc, _ = self.snapshot(data)
            obj = doc.entitydb[h]
            setattr(obj.dxf, field, RED)
            self.assertIn("mleader "+field, dxf.compare(spec, obj, 1e-7))
        doc, _ = self.snapshot(data)
        obj = doc.entitydb[h]
        obj.context.mtext.color = BLUE
        obj.context.leaders[0].lines[0].vertices.pop()
        issues = dxf.compare(spec, obj, 1e-7)
        self.assertIn("mleader branch topology", issues)
        self.assertIn("mleader context color", issues)

    def test_malformed_raw_duplicate_cannot_be_collapsed_by_reader(self):
        data, _ = self.seeds["straight"]
        rows = ascii_rows(data)
        rows.insert(rows.index((305, "}")), (92, str(RED)))
        with self.assertRaisesRegex(ValueError, "duplicate group 92"):
            self.snapshot(ascii_bytes(rows))


if __name__ == "__main__":
    unittest.main()
