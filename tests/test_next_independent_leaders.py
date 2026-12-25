"""ASCII tag guards and in-memory challenges to the independent reader only."""
from collections import Counter
from copy import copy
import json
import unittest

from scripts import independent_readback as ir


BYBLOCK, BYLAYER, RED = -1056964608, -1073741824, -1023410175


def record(groups, context=BYBLOCK, text="example"):
    """A minimal tag sequence, with real overloaded codes in all four scopes."""
    tags = [(0, "MULTILEADER"), (5, "53"), (330, "17"), (100, "AcDbEntity"),
            (8, "NOTES"), (100, "AcDbMLeader"), (300, "CONTEXT_DATA{"), (304, text),
            (90, str(context)), (171, "1"), (91, "-939524096"), (92, "0")]
    for cluster, lines in groups:
        tags += [(302, "LEADER{"), (90, str(cluster))]
        for line, colour in lines:
            tags += [(304, "LEADER_LINE{"), (10, "5.0"), (20, "6.0"), (91, str(line))]
            if colour is not None:
                tags.append((92, str(colour)))
            tags.append((305, "}"))
        tags.append((303, "}"))
    tags += [(301, "}"), (90, "2147483647"), (91, str(BYBLOCK)), (171, "-2"),
             (92, str(BYBLOCK)), (93, str(BYBLOCK)), (1001, "SATURNCAD"), (1000, "id")]
    return ir.Record(tags)


def branches(*values):
    return record([(0, list(enumerate(values)))])


def two_lines(source, first, second):
    """Use only the captured 92/305 adjacency, independently of reader logic."""
    tags = source.tags.copy()
    end0, end1 = [i for i, tag in enumerate(tags) if tag == (305, "}")]
    for end, values in ((end1, second), (end0, first)):
        if tags[end-1][0] != 92:
            raise AssertionError("source no longer has an explicit line colour")
        tags[end-1:end] = [(92, str(value)) for value in values]
    return ir.Record(tags)


class SequenceChecks(unittest.TestCase):
    def test_flat_delta_is_empty_but_position_is_not_equal(self):
        for colour in (RED, BYBLOCK, BYLAYER, 0):
            with self.subTest(colour=colour):
                left, right = branches(colour, None), branches(None, colour)
                self.assertEqual(ir.raw_delta(left, right), {})
                self.assertNotEqual(ir.leader_signature(left), ir.leader_signature(right))
                self.assertNotEqual(ir.leader_colours(left), ir.leader_colours(right))

    def test_explicit_values_and_omissions_keep_order_and_indices(self):
        values = (None, 0, BYBLOCK, BYLAYER, RED, -1, 16711680)
        found = set()
        for a in values:
            for b in values:
                fields = ir.leader_colours(record([(3, [(8, a), (4, b)])]))
                self.assertEqual(fields["branch_slots"], [
                    {"cluster": 3, "line": 8, "colour": a},
                    {"cluster": 3, "line": 4, "colour": b}])
                self.assertEqual(fields["branches"], [n for n in (a, b) if n is not None])
                self.assertEqual(fields["line_count"], 2)
                found.add(json.dumps(fields, sort_keys=True))
        self.assertEqual(len(found), 49)

    def test_distinct_clusters_may_reuse_a_line_number(self):
        a = record([(7, [(2, RED)]), (5, [(2, None)])])
        b = record([(7, [(2, None)]), (5, [(2, RED)])])
        self.assertEqual(ir.raw_delta(a, b), {})
        self.assertNotEqual(ir.leader_colours(a), ir.leader_colours(b))
        self.assertNotEqual(ir.leader_signature(a), ir.leader_signature(b))

    def test_context_text_and_line_break_indices_are_not_structural(self):
        r = record([(3, [(2, 0)])], text="LEADER_LINE{")
        r.tags.insert(r.tags.index((100, "AcDbMLeader")), (92, str(RED)))
        i = r.tags.index((91, "2"))
        r.tags[i:i] = [(90, "1"), (90, "3")]
        r.tags.extend([(1000, "LEADER{"), (1071, str(RED))])
        fields = ir.leader_colours(r)
        self.assertEqual(fields["context"], BYBLOCK)
        self.assertEqual(fields["line_count"], 1)
        self.assertEqual(fields["branches"], [0])
        self.assertEqual(fields["outer_line"], BYBLOCK)
        self.assertEqual(fields["outer_text"], BYBLOCK)
        self.assertEqual(fields["weight"], -2)

    def test_no_positional_slicing_of_background_or_outer_text(self):
        r = branches(RED, None)
        r.tags.remove((92, "0"))
        fields = ir.leader_colours(r)
        self.assertEqual(fields["branches"], [RED])
        self.assertEqual(fields["outer_text"], BYBLOCK)
        self.assertEqual(fields["branch_slots"][1]["colour"], None)

    def test_ambiguous_or_unbalanced_scopes_fail_closed(self):
        good = branches(RED, None)
        bad = [record([(0, [(1, RED), (1, None)])]),
               record([(0, [(1, RED)]), (0, [(2, None)])]), record([(0, [])])]
        for old, replacements in [
            ((300, "CONTEXT_DATA{"), [(300, "OTHER{")]),
            ((302, "LEADER{"), [(302, "LEADER{"), (302, "LEADER{")]),
            ((305, "}"), [(303, "}")]), ((303, "}"), [(303, "x")]),
            ((301, "}"), []), ((301, "}"), [(301, "}"), (301, "}")]),
            ((90, "0"), []), ((91, "0"), []), ((91, "0"), [(91, "-1")]),
            ((91, "0"), [(91, "0"), (91, "0")]),
            ((92, str(RED)), [(92, str(RED)), (92, str(RED))]),
            ((92, "0"), [(92, "0"), (92, "0")]),
            ((90, str(BYBLOCK)), [(90, str(BYBLOCK)), (90, str(BYLAYER))]),
            ((92, str(BYBLOCK)), [(92, str(BYBLOCK)), (92, "1")]),
            ((92, str(RED)), [(92, "2.5")]), ((92, str(RED)), [(92, "4294967296")]),
            ((100, "AcDbMLeader"), []),
            ((100, "AcDbMLeader"), [(1001, "other"), (100, "AcDbMLeader")]),
            ((100, "AcDbMLeader"), [(100, "AcDbMLeader"), (100, "AcDbMLeader")]),
            ((305, "}"), [(1001, "other"), (305, "}")]),
            ((305, "}"), [(100, "AcDbEntity"), (305, "}")]),
        ]:
            tags = good.tags.copy()
            i = tags.index(old)
            tags[i:i+1] = replacements
            bad.append(ir.Record(tags))
        for i, broken in enumerate(bad):
            with self.subTest(i=i):
                for parse in (ir.leader_colours, ir.leader_signature):
                    with self.assertRaises(ValueError):
                        parse(broken)


class RecordedLeaders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            source = ir.directory(ir.ROOT)
        except FileNotFoundError:
            raise unittest.SkipTest("六组原始快照不存在，未复验实物")
        for case in ir.CASES:
            try:
                ir.check_path(source / f"com-{case}-01")
            except FileNotFoundError:
                continue
            break
        else:
            raise unittest.SkipTest("六组原始快照不存在，未复验实物")
        # A partial archive must fail, not skip.
        cls.results = {name: ir.capture(name) for name in ir.CASES}
        root = ir.check_path(source / "com-inch-01")
        state, out = ir.check_path(root / "state"), ir.check_path(root / "out")
        path, = state.glob("*.request.json")
        cls.sheet = json.loads(ir.check_path(path).read_text(encoding="utf-8-sig"))["sheet"]
        cls.a, cls.b = [ir.Drawing(ir.check_path(out / (side + ".dxf")).read_bytes())
                        for side in ("working", "readback")]

    @classmethod
    def tearDownClass(cls):
        for case, result in cls.results.items():
            package = ir.check_path(ir.ROOT / f"com-{case}-01")
            for relative, digest in result["input_sha256"].items():
                if digest != ir.digest(ir.check_path(package / relative).read_bytes()):
                    raise AssertionError("capture bytes changed")

    def compare(self, key, left, right):
        a, b = copy(self.a), copy(self.b)
        a.model, b.model = a.model | {key: left}, b.model | {key: right}
        return ir.compare(a, b, self.sheet)

    def test_six_captures_keep_all_original_failures_and_review_counts(self):
        for name, result in self.results.items():
            with self.subTest(case=name):
                self.assertFalse(result["alerts"])
                self.assertEqual(result["original_failures"],
                                 ["raw-plot:duplicate_PageMode", "independent:duplicate_PageMode"])
                self.assertEqual(ir.summary(result)["leader_colour_review"], {
                    "requires_review": name == "inch",
                    "context_changes": 24 if name == "inch" else 0,
                    "branch_omissions": 32 if name == "inch" else 0})
        inch = self.results["inch"]
        self.assertEqual(len(inch["observations"]["leader_colour_fields_changed"]), 24)
        review = inch["leader_colour_review"]
        self.assertCountEqual(review["context_changes"], inch["leaders"])
        expected = set()
        for key, (a, b) in inch["leaders"].items():
            self.assertEqual((a["context"], b["context"]), (BYBLOCK, BYLAYER))
            self.assertEqual(a["branches"], [BYBLOCK] * a["line_count"])
            self.assertEqual(b["branches"], [])
            self.assertEqual(b["line_count"], len(b["branch_slots"]))
            for i, item in enumerate(b["branch_slots"]):
                self.assertEqual(item, {"cluster": 0, "line": i, "colour": None})
                self.assertEqual(a["branch_slots"][i], item | {"colour": BYBLOCK})
                expected.add((key, 0, i))
        self.assertEqual(Counter((r["id"], r["cluster"], r["line"])
                                 for r in review["branch_omissions"]), Counter(expected))

    def test_relocating_one_explicit_92_alerts_for_straight_and_spline(self):
        for key, handle in (("bankIN00", "53"), ("bankIN03", "98")):
            source = self.a.model[key]
            self.assertEqual(source.get(5), handle)
            for value in (RED, BYBLOCK, BYLAYER, 0):
                with self.subTest(handle=handle, value=value):
                    left, right = two_lines(source, [value], []), two_lines(source, [], [value])
                    result = self.compare(key, left, right)
                    self.assertFalse(result["entities"][key]["delta"])
                    self.assertIn(key, result["observations"]["leader_colour_fields_changed"])
                    self.assertIn("unexplained_leader_colour:" + key, result["alerts"])
                    self.assertFalse(result["entities"][key]["core_equal"])

    def test_unchanged_mixed_slots_are_not_an_anomaly(self):
        key = "bankIN00"
        for values in (([RED], []), ([], [0]), ([], [])):
            row = two_lines(self.a.model[key], *values)
            result = self.compare(key, row, ir.Record(row.tags.copy()))
            self.assertEqual(result["alerts"], [])
            self.assertNotIn(key, result["observations"]["leader_colour_fields_changed"])
            self.assertTrue(result["entities"][key]["core_equal"])

    def test_review_does_not_authorize_reordering_or_another_parent_colour(self):
        key = "bankIN00"
        a, b = self.a.model[key], self.b.model[key]
        # The colour still belongs to the same slot, but its ordered position
        # is no longer the one recorded in the paired exports.
        for code, field in ((90, (90, str(BYBLOCK))), (92, (92, str(BYBLOCK)))):
            with self.subTest(code=code):
                tags = a.tags.copy()
                i = tags.index(field)
                tags[i-1], tags[i] = tags[i], tags[i-1]
                altered = ir.Record(tags)
                self.assertEqual(ir.raw_delta(a, altered), {})
                self.assertEqual(ir.leader_colours(a), ir.leader_colours(altered))
                self.assertNotEqual(ir.leader_signature(a), ir.leader_signature(altered))
                self.assertIn("unexplained_leader_colour:" + key, self.compare(key, altered, b)["alerts"])

        def red_parent(row):
            return ir.Record([(c, str(RED) if c == 91 and int(v) == BYBLOCK else v)
                              for c, v in row.tags])

        result = self.compare(key, red_parent(a), red_parent(b))
        self.assertIn("unexplained_leader_colour:" + key, result["alerts"])

    def test_known_omission_must_match_every_branch_exactly_once(self):
        key = "bankIN00"
        a, b = self.a.model[key], self.b.model[key]
        for invalid in (two_lines(a, [BYBLOCK, BYBLOCK], []), two_lines(a, [BYBLOCK], []),
                        two_lines(a, [BYBLOCK], [RED])):
            result = self.compare(key, invalid, b)
            self.assertIn("unexplained_leader_colour:" + key, result["alerts"])
        # Removing a colour without the paired context change, or reversing
        # the capture direction, is not the observed transition.
        for left, right in ((a, two_lines(a, [], [])), (b, a)):
            self.assertIn("unexplained_leader_colour:" + key, self.compare(key, left, right)["alerts"])

    def test_sole_outer_text_colour_cannot_be_reassigned(self):
        key = "bankIN03"
        left = two_lines(self.a.model[key], [], [])
        del left.tags[next(i for i, (c, _) in enumerate(left.tags) if c == 92)]
        self.assertEqual(len(left.all(92)), 1)
        for destination in ((305, "}"), (100, "AcDbMLeader"), (301, "}"), (1001, "SATURNCAD")):
            tags = left.tags.copy()
            value = tags.pop(next(i for i, (c, _) in enumerate(tags) if c == 92))
            i = tags.index(destination) + int(destination == (1001, "SATURNCAD"))
            tags.insert(i, value)
            right = ir.Record(tags)
            self.assertEqual(ir.raw_delta(left, right), {})
            report = self.compare(key, left, right)
            self.assertIn("unexplained_leader_colour:" + key, report["alerts"])

    def test_known_pair_cannot_mask_other_colour_or_identity_changes(self):
        key = "bankIN00"
        for original, replacement in (((5, "53"), (5, "1AA")), ((330, "17"), (330, "18")),
                                      ((91, "1"), (91, "8")), ((90, "0"), (90, "8")),
                                      ((92, str(BYBLOCK)), (92, str(RED))),
                                      ((92, "0"), (92, "1")), ((93, str(BYBLOCK)), (93, "0")),
                                      ((91, str(BYBLOCK)), (91, str(RED)))):
            with self.subTest(original=original):
                tags = self.b.model[key].tags.copy()
                i = next(i for i, (c, v) in enumerate(tags) if (c, v.strip()) == original)
                tags[i] = replacement
                report = self.compare(key, self.a.model[key], ir.Record(tags))
                self.assertIn("unexplained_leader_colour:" + key, report["alerts"])
                self.assertIn("definition:" + key, report["alerts"])

    def test_malformed_leader_is_an_alert_without_hiding_other_objects(self):
        key = "bankIN00"
        tags = self.b.model[key].tags.copy()
        tags[tags.index((305, "}"))] = (303, "}")
        result = self.compare(key, self.a.model[key], ir.Record(tags))
        self.assertIn("unexplained_leader_colour:" + key, result["alerts"])
        self.assertIn("definition:" + key, result["alerts"])
        self.assertIn("leader_parse_error", result["entities"][key])
        self.assertEqual(len(result["entities"]), 354)
        self.assertEqual(len(result["leader_colour_review"]["context_changes"]), 23)


if __name__ == "__main__":
    unittest.main()
