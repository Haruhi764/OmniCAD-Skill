"""Whole adapter boundary with metered dispatch doubles and real DXF reads."""
from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from saturncad import backend, cli, native_sampling as sampling, records, supervisor
from test_next_sampling import Document, fixture


class Stage(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.out=self.root/"中文 副本"
        self.source=self.root/"seed.dxf"
        self.worker=Mock(side_effect=AssertionError("Unexpected job"))
        self.host=Mock()
        self.app=NS(Visible=False)
        self.driver=backend.AutoCAD()
        for p in (patch.dict(sys.modules,{"pythoncom":NS(IID_IUnknown=object())}),
                  patch.object(backend,"connect",return_value=self.app),
                  patch.object(backend,"owned_documents",return_value=nullcontext(self.host)),
                  patch.object(backend,"session_identity",return_value=NS(report=lambda:{"simulated":True})),
                  patch.object(backend,"edit_samples",side_effect=self.discover)):
            p.start()
            self.addCleanup(p.stop)

    def prepare(self,n=60):
        self.plan=fixture(self.source,n)
        self.doc=Document(self.out/"drawing.dwg",self.plan)
        self.host.open.return_value=self.doc
        self.host.bind.return_value=self.doc
        self.host.save.side_effect=self.export
        self.calls=0
        self.addCleanup(self.doc.no_writes)

    def export(self,doc,source,output,fmt):
        if fmt==65:
            records.copy_new(self.source,output)
        else:
            output.write_bytes(b"simulated, no AutoCAD")

    def discover(self,c,*,rebind,resolve_inputs=None):
        self.calls+=1
        self.assertEqual(self.calls,1)
        _,samples=(resolve_inputs or backend._edit_inputs)(c,rebind,check=backend._document_guard(c))
        return {k:e.Handle for k,(_,e) in samples.items()}

    def publish(self):
        return self.driver.publish(self.source,self.out,None,True,indexed_sampling=True,
                                   expected_seed_sha256=self.plan.seed_sha256)

    def test_adapter_validates_export_before_returning_discovery(self):
        self.prepare()
        report=self.publish()
        self.assertEqual(report["sampling"]["method"],"handles")
        self.assertEqual(len(self.doc.lookups),2)
        self.assertEqual(report["sampling"]["model_entities"],60)
        self.assertEqual(self.host.save.call_count,2)
        args=dict(operation="publish",source_sha256=self.plan.seed_sha256,indexed_sampling=True)
        supervisor._artifact_hashes(report,self.out,args)
        with self.assertRaisesRegex(ValueError,"indexed sampling"):
            supervisor._artifact_hashes(dict(report,sampling={}),self.out,args)
        with Path(report["readback"]).open("ab") as stream:
            stream.write(b"\n")
        with self.assertRaisesRegex(ValueError,"indexed sampling"):
            supervisor._artifact_hashes(report,self.out,args)

    def test_small_cases_do_not_pay_for_handle_lookups(self):
        self.prepare(5)
        self.assertEqual(self.publish()["sampling"]["method"],"full_scan")
        self.assertEqual(self.doc.lookups,[])

    def test_mismatch_live_index_cannot_trigger_a_second_discovery_or_export(self):
        self.prepare()
        self.doc.space.items.reverse()
        with self.assertRaises(sampling.SamplingError):
            self.publish()
        self.assertEqual(self.calls,1)
        self.assertEqual(self.host.save.call_count,1)

    def test_forged_sample_report_stops_after_files_are_preserved(self):
        self.prepare()
        with patch.object(backend,"edit_samples",return_value={}):
            with self.assertRaises(sampling.SamplingError):
                self.publish()
        self.assertTrue((self.out/"drawing.dwg").exists())
        self.assertTrue((self.out/"readback.dxf").exists())
        self.assertEqual(self.host.save.call_count,2)

    def test_replacement_of_staged_input_precedes_any_open(self):
        self.prepare()
        def stage(source,dest):
            dest.write_bytes(b"different DXF")
        with patch.object(backend,"copy_new",side_effect=stage):
            with self.assertRaisesRegex(ValueError,"Staged DXF"):
                self.publish()
        self.host.open.assert_not_called()

    def test_preflight_changed_before_lock_never_spends_budget_or_trips_circuit(self):
        self.prepare()
        req={"operation":"publish","source":str(self.source),"destination":str(self.out),
             "verified":True,"audited_sha256":self.plan.seed_sha256}
        self.source.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError,"since preflight"):
            supervisor.execute(req,state=self.root,global_state=self.root,runner=self.worker)
        self.worker.assert_not_called()
        for name in ("usage.json","circuit.json","native-in-progress.json"):
            self.assertFalse((self.root/name).exists())
        self.assertFalse(self.out.exists())

    def test_missing_explicit_native_verification_is_never_silent(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError,"verify-native"):
            self.driver.publish(self.source,self.out,None,indexed_sampling=True)
        backend.connect.assert_not_called()
        args=cli.parser().parse_args(["publish","job.json","model.dxf","output","--indexed-sampling"])
        self.assertTrue(args.indexed_sampling)
        self.assertFalse(args.verify_native)
