"""Read-only proxy faults and an A/B comparison with the existing scanner."""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import ezdxf

from saturncad import backend, dxf, native_sampling as sampling, records


EVIDENCE = Path(".local/evidence/sampling")
OFFICE = Path(".local/evidence/com-office-01/out")
SHEET = Path(".local/evidence/corpus/sheets/A-01.dxf")


class Busy(Exception):
    hresult = -2147418111


class Disconnected(Exception):
    hresult = 0x80010108


class Meter:
    """Count logical property gets and method calls, not Python name resolution."""
    def __init__(self, calls, **values):
        self.calls = calls
        vars(self).update(values)

    def __getattribute__(self, name):
        if name[0].isupper() and name not in {"Item", "HandleToObject", "QueryInterface"}:
            self.calls[type(self).__name__ + "." + name] += 1
        return object.__getattribute__(self, name)


class Dispatch(Meter):
    def QueryInterface(self, _iid):
        self.calls["QueryInterface"] += 1
        return self.identity


class Model(Meter):
    def Item(self, index):
        self.calls["Model.Item"] += 1
        self.indices.append(index)
        return self.items[index]


class Entity(Meter):
    pass


class Document(Meter):
    def __init__(self, path, plan, *, identity=None):
        calls = Counter()
        super().__init__(calls, FullName=str(path), ReadOnly=False,
                         SelectionSets=NS(Add=Mock(side_effect=AssertionError("unexpected write"))))
        self._oleobj_ = Dispatch(calls, identity=identity if identity is not None else object())
        self.space = self.ModelSpace = Model(calls, Document=self, Handle=plan.model_handle,
                                             ObjectID=2**32+23, Count=plan.model_count, indices=[])
        self.space.items = [
            Entity(calls, Document=self, Handle=m.handle, OwnerID=2**32+23,
                   ObjectName=m.kind, ObjectID=2**33+i, Move=Mock(side_effect=AssertionError("write")))
            for i, m in enumerate(plan.members)
        ]
        self.mapping = {m.handle: self.space.items[i] for i, m in enumerate(plan.members)}
        self.hook = None
        self.lookups = []

    def HandleToObject(self, handle):
        self.calls["Document.HandleToObject"] += 1
        self.lookups.append(handle)
        if self.hook is not None:
            self.hook(self, handle)
        return self.mapping[handle]

    def no_writes(self):
        vars(self)["SelectionSets"].Add.assert_not_called()
        for entity in self.space.items:
            vars(entity)["Move"].assert_not_called()


def fixture(path, count=8):
    drawing = ezdxf.new("R2018")
    drawing.appids.new(dxf.APPID)
    model = drawing.modelspace()
    for index in range(count):
        if index == count-1 and count > 1:
            entity = model.add_circle((0, 0), 1)
        else:
            entity = model.add_line((0, index), (10, index))
        entity.set_xdata(dxf.APPID, [(1000, f"sample-{index}")])
    dxf.save_new(drawing, path)
    return sampling.build_plan(path, expected_sha256=records.digest(path))


class SamplingTests(TestCase):
    def setUp(self):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=EVIDENCE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.dwg = self.root / "drawing.dwg"
        self.plan = fixture(self.root / "seed.dxf")
        self.doc = Document(self.dwg, self.plan)
        self.addCleanup(self.doc.no_writes)
        modules = patch.dict(sys.modules, {"pythoncom": NS(IID_IUnknown=object())})
        modules.start()
        self.addCleanup(modules.stop)
        delay = patch.object(backend, "_read_delay")
        self.wait = delay.start()
        self.addCleanup(delay.stop)

    def sample(self, **kwargs):
        return sampling.sample_inputs(self.doc, self.plan, expected_dwg=self.dwg, **kwargs)

    def compare(self, plan, live):
        old = Document(self.dwg, live)
        new = Document(self.dwg, live)
        check_a = backend._document_guard(old)
        check_b = backend._document_guard(new)
        old.calls.clear()
        new.calls.clear()
        _, baseline = backend._edit_inputs(old, None, check=check_a)
        fast = sampling.sample_inputs(new, plan, expected_dwg=self.dwg, check=check_b)
        self.assertEqual(fast.method, "handles")
        self.assertIsNone(fast.fallback_reason)
        self.assertEqual(new.lookups, [handle for _, handle in plan.targets.values()])
        self.assertEqual(new.space.indices, [i for i, _ in plan.targets.values()])
        visited = (max(i for i, _ in plan.targets.values()) + 1
                   if plan.targets.keys() == backend.EDITABLE_KINDS else plan.model_count)
        self.assertEqual(old.space.indices, list(range(visited)))
        a = dict(old.calls)
        b = dict(new.calls)
        self.assertEqual(sum(a.values()), 5 + 2 * visited)
        self.assertEqual(sum(b.values()), 26 + 11 * len(plan.targets))
        self.assertEqual(sampling.prefer_handles(plan), sum(b.values()) < sum(a.values()))

        def members(samples):
            return {kind: (i, obj.Handle) for kind, (i, obj) in samples.items()}
        self.assertEqual(members(baseline), plan.targets)
        self.assertEqual(members(fast.candidates), plan.targets)
        old.no_writes()
        new.no_writes()
        return {"model_count": plan.model_count, "counts": plan.counts, "targets": plan.targets,
                "prefer_handles": sampling.prefer_handles(plan),
                "old": a, "fast": b, "old_total": sum(a.values()), "fast_total": sum(b.values())}

    @skipUnless(OFFICE.is_dir(), "Local Windows 2023 evidence is not distributed with the package")
    def test_a01_windows_2023_report_seed_readback_and_metered_calls(self):
        paths = [SHEET, OFFICE / "working.dxf", OFFICE / "readback.dxf", OFFICE / "report.json"]
        before = [records.digest(p) for p in paths]
        self.assertEqual(before[0], before[1])
        native = json.loads(paths[3].read_bytes())["autocad"]
        self.assertEqual(native["host"]["year"], 2023)
        plan = sampling.build_plan(paths[1], expected_sha256=before[0])
        live = sampling.build_plan(paths[2], expected_sha256=before[2])
        proof = sampling.verify_readback(plan, paths[2], native["edit_samples"],
                                         model_count=native["model_entities"])
        self.assertEqual(proof["readback_sha256"], before[2])
        self.assertEqual(plan.counts, {"AcDbHatch": 81, "AcDbText": 22, "AcDbLine": 250,
                                      "AcDbPolyline": 172, "AcDbArc": 14,
                                      "AcDbRotatedDimension": 16, "AcDbCircle": 21})
        self.assertEqual(plan.model_count, 576)
        self.assertEqual({kind: h for kind, (_, h) in plan.targets.items()}, native["edit_samples"])
        result = self.compare(plan, live)
        self.assertEqual(result["old"]["Model.Item"], 576)
        self.assertEqual(result["fast"]["Document.HandleToObject"], 7)
        self.assertLess(result["fast_total"], result["old_total"] / 10)
        self.assertEqual(before, [records.digest(p) for p in paths])
        result.update(proof, host_year=2023, basis="simulated dispatch reads on A-01 membership")
        (EVIDENCE / "a01-calls.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    def test_late_rare_class_and_small_model_costs(self):
        results = []
        for count in (1, 32, 576, 2048):
            plan = fixture(self.root / f"model-{count}.dxf", count)
            result = self.compare(plan, plan)
            self.assertEqual(result["fast"]["Model.Item"], min(2, count))
            if count > 1:
                self.assertEqual(result["targets"]["AcDbCircle"][0], count-1)
            results.append(result)
        self.assertEqual(results[1]["fast"], results[-1]["fast"])
        self.assertLess(results[-1]["fast_total"], results[-1]["old_total"] / 50)
        (EVIDENCE / "scaling.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    def test_early_exit_of_full_scanner_is_included_in_the_decision(self):
        from test_next_sampling_inventory import all_classes, tag
        doc = all_classes()
        m = doc.modelspace()
        for i in range(200):
            tag(m.add_line((0, i), (1, i)), f"extra-{i}")
        path = self.root / "all.dxf"
        dxf.save_new(doc, path)
        plan = sampling.build_plan(path, expected_sha256=records.digest(path))
        result = self.compare(plan, plan)
        self.assertEqual(result["old"]["Model.Item"], 18)
        self.assertFalse(result["prefer_handles"])
        (EVIDENCE / "early-exit.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    def test_unknown_lookup_discards_partial_candidates_and_calls_existing_scanner_once(self):
        second = self.plan.targets["AcDbCircle"][1]
        del self.doc.mapping[second]
        with patch.object(backend, "_edit_inputs", wraps=backend._edit_inputs) as scan:
            result = self.sample()
        scan.assert_called_once()
        self.assertEqual(result.method, "full_scan")
        self.assertEqual(result.fallback_reason, "handle_lookup_unavailable")
        self.assertEqual(self.doc.space.indices, list(range(self.plan.model_count)))
        self.assertEqual({k: (i, e.Handle) for k, (i, e) in result.candidates.items()}, self.plan.targets)

    def test_lookup_disabled_never_falls_back_when_not_requested(self):
        self.doc.HandleToObject = None
        with patch.object(backend, "_edit_inputs") as scan, self.assertRaises(sampling.SamplingError):
            self.sample(allow_fallback=False)
        scan.assert_not_called()

    def test_fallback_cannot_accept_wrong_sample_or_partial_scan(self):
        self.doc.HandleToObject = None
        with patch.object(backend, "_edit_inputs", return_value=(object(), {})), \
                self.assertRaisesRegex(sampling.SamplingError, "Incomplete"):
            self.sample()
        self.doc.space.items[0].Handle = "FF"
        with self.assertRaisesRegex(sampling.SamplingError, "handle"):
            self.sample()

    def test_disconnected_or_permanently_busy_lookup_never_scans(self):
        for exc, waits in ((Disconnected(), 0), (Busy(), backend.READ_ATTEMPTS-1)):
            with self.subTest(exc=type(exc)), patch.object(backend, "_edit_inputs") as scan:
                self.wait.reset_mock()
                self.doc.hook = Mock(side_effect=exc)
                with self.assertRaises(type(exc)):
                    self.sample()
                self.assertEqual(self.wait.call_count, waits)
                scan.assert_not_called()

    def test_wrapped_disconnect_is_not_a_missing_method(self):
        def unavailable(*_):
            try:
                raise Disconnected()
            except Disconnected as exc:
                raise AttributeError("lost dispatch") from exc
        self.doc.hook = unavailable
        with patch.object(backend, "_edit_inputs") as scan, self.assertRaises(AttributeError) as failure:
            self.sample()
        self.assertEqual(backend.classify(failure.exception), "disconnected")
        self.wait.assert_not_called()
        scan.assert_not_called()

    def test_stale_lookup_can_recover_without_starting_a_full_scan(self):
        self.doc.HandleToObject = None
        fresh = Document(self.dwg, self.plan, identity=self.doc._oleobj_.identity)
        with patch.object(backend, "_edit_inputs") as scan:
            result = self.sample(rebind=lambda: fresh)
        self.assertEqual(result.method, "handles")
        scan.assert_not_called()
        fresh.no_writes()

    def test_fallback_rebind_ownership_failure_does_not_start_scan(self):
        self.doc.HandleToObject = None
        other = Document(self.dwg, self.plan)
        bind = Mock(side_effect=[self.doc, other])
        with patch.object(backend, "_edit_inputs") as scan, self.assertRaises(RuntimeError):
            self.sample(rebind=bind)
        self.assertEqual(bind.call_count, 2)
        scan.assert_not_called()

    def test_method_call_failure_does_not_turn_into_a_blind_scan(self):
        failure = RuntimeError("unexpected dispatch error")
        self.doc.hook = Mock(side_effect=failure)
        with patch.object(backend, "_edit_inputs") as scan, self.assertRaises(RuntimeError) as result:
            self.sample()
        self.assertIs(result.exception, failure)
        scan.assert_not_called()

    def test_busy_on_second_class_discards_stale_first_proxy(self):
        fresh = Document(self.dwg, self.plan, identity=self.doc._oleobj_.identity)
        self.doc.hook = Mock(side_effect=[None, Busy()])
        bind = Mock(return_value=fresh)
        result = self.sample(rebind=bind)
        bind.assert_called_once()
        self.assertEqual(result.method, "handles")
        self.assertIs(result.selection_sets, fresh.SelectionSets)
        self.assertTrue(all(e.Document is fresh for _, e in result.candidates.values()))
        fresh.no_writes()

    def test_same_filename_new_document_after_busy_is_not_owned(self):
        self.doc.hook = Mock(side_effect=Busy())
        other = Document(self.dwg, self.plan)
        with self.assertRaisesRegex(RuntimeError, "document changed"):
            self.sample(rebind=lambda: other)
        self.assertFalse(other.lookups)
        other.no_writes()

    def test_wrong_path_or_missing_identity_is_rejected_before_handle_lookup(self):
        self.doc.FullName = str(self.root / "different.dwg")
        with self.assertRaises(RuntimeError):
            self.sample()
        self.doc.FullName = str(self.dwg)
        del self.doc._oleobj_
        with self.assertRaisesRegex(sampling.SamplingError, "identity"):
            self.sample()
        self.assertFalse(self.doc.lookups)

    def test_caller_guard_cannot_be_bypassed(self):
        with self.assertRaisesRegex(RuntimeError, "lost ownership"):
            self.sample(check=Mock(side_effect=RuntimeError("lost ownership")))
        self.assertFalse(self.doc.lookups)

    def test_document_becoming_readonly_during_lookup_is_rejected(self):
        self.doc.hook = lambda doc, _: setattr(doc, "ReadOnly", True)
        with self.assertRaisesRegex(sampling.SamplingError, "read-only"):
            self.sample()

    def test_unverified_dwg_or_empty_native_identity_is_rejected(self):
        for path in (self.plan.seed, Path("drawing.dwg")):
            with self.subTest(path=path), self.assertRaises(sampling.SamplingError):
                sampling.sample_inputs(self.doc, self.plan, expected_dwg=path)
        self.doc._oleobj_.identity = None
        with self.assertRaisesRegex(sampling.SamplingError, "identity"):
            self.sample()
        self.assertFalse(self.doc.lookups)

    def test_model_owner_count_and_readonly_faults_fail_before_lookup(self):
        other = Document(self.dwg, self.plan)
        for obj, attr, value in ((self.doc, "ReadOnly", True), (self.doc.space, "Count", 9),
                                 (self.doc.space, "Count", 8.), (self.doc.space, "ObjectID", True),
                                 (self.doc.space, "Handle", "BAD"), (self.doc.space, "Document", other)):
            with self.subTest(attr=attr, value=value), patch.object(obj, attr, value), \
                    self.assertRaises((RuntimeError, sampling.SamplingError)):
                self.sample()
        self.assertFalse(self.doc.lookups)

    def test_foreign_wrong_kind_handle_and_truncated_owner_are_not_scan_fallbacks(self):
        target = self.doc.space.items[0]
        other = Document(self.dwg, self.plan)
        for attr, value in (("ObjectName", "AcDbCircle"), ("Handle", "A55"),
                            ("OwnerID", 23), ("OwnerID", True), ("Document", other),
                            ("ObjectID", self.doc.space.ObjectID), ("ObjectID", 0)):
            with self.subTest(attr=attr), patch.object(target, attr, value), \
                    patch.object(backend, "_edit_inputs") as scan, \
                    self.assertRaises((RuntimeError, sampling.SamplingError)):
                self.sample()
            scan.assert_not_called()

    def test_live_position_disagrees_with_handle_lookup(self):
        self.doc.space.items.reverse()
        with self.assertRaisesRegex(sampling.SamplingError, "index"):
            self.sample()

    def test_duplicate_object_ids_do_not_verify_distinct_classes(self):
        self.doc.space.items[-1].ObjectID = self.doc.space.items[0].ObjectID
        with self.assertRaisesRegex(sampling.SamplingError, "Ambiguous"):
            self.sample()

    def test_model_count_drift_during_lookup_detected_at_exit(self):
        self.doc.hook = lambda doc, _: setattr(doc.space, "Count", 9)
        with self.assertRaisesRegex(sampling.SamplingError, "count"):
            self.sample()

    def test_model_record_cannot_change_during_rebind(self):
        self.doc.hook = Mock(side_effect=Busy())
        fresh = Document(self.dwg, self.plan, identity=self.doc._oleobj_.identity)
        fresh.space.ObjectID += 1
        with self.assertRaisesRegex(sampling.SamplingError, "model-space"):
            self.sample(rebind=lambda: fresh)
        self.assertFalse(fresh.lookups)

    def test_seed_changed_while_resolving_cannot_release_candidates(self):
        def change(*_):
            self.plan.seed.write_bytes(b"modified while looking up the model")
        self.doc.hook = change
        with self.assertRaisesRegex(sampling.SamplingError, "Seed changed"):
            self.sample()

    def test_equal_count_unsampled_substitution_requires_the_final_gate(self):
        self.doc.space.items[3].ObjectName = "AcDbArc"
        result = self.sample()
        self.assertNotIn(3, self.doc.space.indices)
        drawing = ezdxf.readfile(self.plan.seed)
        model = drawing.modelspace()
        model.delete_entity(model[3])
        model.add_arc((0, 0), 3, 0, 40).set_xdata(dxf.APPID, [(1000, "sample-3")])
        export = self.root / "readback.dxf"
        dxf.save_new(drawing, export)
        edits = {k: e.Handle for k, (_, e) in result.candidates.items()}
        with self.assertRaisesRegex(sampling.SamplingError, "counts"):
            sampling.verify_readback(self.plan, export, edits, model_count=len(model))

    def test_existing_edit_loop_can_consume_fast_proxies_without_replaying_writes(self):
        # Only in this test, inject discovery at the existing read-only seam.
        # All writes below are recorded on synthetic objects.
        doc = Document(self.dwg, self.plan)
        pick = Mock(Count=1)
        select = doc.SelectionSets.Add = Mock(return_value=pick)

        def install_moves(entity):
            entity.x = 0.
            entity.GetBoundingBox = lambda: ((entity.x, 0., 0.), (entity.x+1, 0., 0.))
            def move(start, end):
                entity.x += end[0] - start[0]
            entity.Move = Mock(side_effect=move)
        for item in doc.space.items:
            install_moves(item)

        def discover(document, rebind, *, check):
            sampled = sampling.sample_inputs(document, self.plan, expected_dwg=self.dwg,
                                             rebind=rebind, check=check, allow_fallback=False)
            self.assertEqual(sampled.method, "handles")
            select.assert_not_called()
            for entity in doc.space.items:
                entity.Move.assert_not_called()
            return sampled.selection_sets, sampled.candidates

        modules = {"pythoncom": NS(IID_IUnknown=object(), VT_ARRAY=1, VT_R8=4, VT_DISPATCH=2),
                   "win32com.client": NS(VARIANT=lambda _, value: value)}
        with patch.dict(sys.modules, modules), patch.object(backend, "_edit_inputs", side_effect=discover):
            edits = backend.edit_samples(doc, rebind=lambda: doc, unit_mm=25.4)
        self.assertEqual(edits, {k: h for k, (_, h) in self.plan.targets.items()})
        select.assert_called_once()
        pick.Delete.assert_called_once()
        self.assertEqual(pick.AddItems.call_count, 2)
        for i, entity in enumerate(doc.space.items):
            self.assertEqual(entity.Move.call_count, 2 if i in (0, 7) else 0)
            self.assertEqual(entity.x, 0.)
        export = self.root / "readback.dxf"
        dxf.save_new(ezdxf.readfile(self.plan.seed), export)
        proof = sampling.verify_readback(self.plan, export, edits, model_count=self.plan.model_count)
        self.assertEqual(proof["counts"], self.plan.counts)
