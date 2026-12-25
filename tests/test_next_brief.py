"""Condensation must never lose evidence, suppress a gate or self-authorize."""
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from saturncad import cli, dxf, records
from test_v13 import job, spec


class Brief(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.model = self.root / "图纸.dxf"
        self.manifest = self.root / "图纸.json"
        self.work = job([spec("line","L",start=[0,0],end=[400,0])])
        self.work.pop("sheet",None)
        self.work.pop("drafting",None)
        self.work["requirements"] = [dict(id=f"v{i}",scope="required",statement="Review",source="Drawing",visual=True,entities=["L"]) for i in range(60)]
        records.write_json(self.manifest,self.work)
        dxf.save_new(dxf.build(self.work),self.model)
        self.opts = ["audit",str(self.manifest),str(self.model)]

    def invoke(self,args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = cli.main(args)
            except SystemExit as exc:
                self.fail(stderr.getvalue() or str(exc))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_unresolved_visual_blockers_survive_and_proof_matches_exactly(self):
        a, b = self.root / "a.json", self.root / "b.json"
        base,full,err = self.invoke(self.opts+["--report",str(a)])
        self.assertEqual(base,2,err)
        rc,raw,err = self.invoke(self.opts+["--report",str(b),"--brief"])
        self.assertEqual(rc,base,err)
        self.assertEqual(a.read_bytes(),b.read_bytes())
        evidence = json.loads(raw)
        self.assertEqual(evidence["report_sha256"],sha256(a.read_bytes()).hexdigest())
        self.assertFalse(evidence["release_authorized"])
        self.assertFalse(evidence["candidate_ready"])
        self.assertEqual(evidence["blocking"]["count"],60)
        self.assertEqual(evidence["blocking"]["omitted"],55)
        self.assertLess(len(raw),len(full)*.15)

    def test_no_truncation_without_persistent_record(self):
        with patch.object(cli,"run",side_effect=AssertionError("Should fail before work")):
            rc,out,reason = self.invoke(self.opts+["--brief"])
        self.assertEqual(rc,1)
        self.assertIn("--report",reason)
        self.assertEqual(out,"")

    def test_bad_measurement_names_a_culprit(self):
        doc = ezdxf.readfile(self.model)
        doc.modelspace()[0].dxf.end=(42,3)
        doc.saveas(self.root / "different.dxf")
        out=self.root/"qa.json"
        rc,s,err=self.invoke(self.opts[:2]+[str(self.root/"different.dxf"),"--brief","--report",str(out)])
        self.assertEqual(rc,2,err)
        info=json.loads(s)
        self.assertIn("L",info["entity_errors"]["sample"])
        self.assertFalse(info["checks_clear"])
        self.assertEqual(info["exit_code"],rc)

    def test_oqa_incomplete_is_exposed_even_when_command_returns_zero(self):
        out=self.root/"oqa.json"
        rc,s,err=self.invoke(["oqa",str(self.model),"--job",str(self.manifest),"--mode","full","--brief","--report",str(out)])
        full=json.loads(out.read_bytes())
        brief=json.loads(s)
        self.assertEqual(brief["coverage"],full["coverage"])
        self.assertGreater(brief["pending"]["count"],0)
        self.assertEqual(brief["exit_code"],rc)
        self.assertFalse(brief["release_authorized"])

    def test_missing_roles_in_contract_preserved(self):
        out=self.root/"strict.json"
        contract=self.root/"contract.json"
        records.write_json(contract,{"model_units":4,"roles":{}})
        rc,s,err=self.invoke(["accept",str(self.model),"--domain","civil","--contract",str(contract),"--brief","--report",str(out)])
        self.assertEqual(rc,2,err)
        full=json.loads(out.read_bytes())
        brief=json.loads(s)
        self.assertEqual(brief["verdict"],full["verdict"])
        self.assertEqual(brief["hard_pending"]["count"],len(full["hard_pending"]))
        self.assertEqual(brief["hard_failures"]["count"],len(full["hard_failures"]))
        self.assertFalse(brief["release_authorized"])

    def test_changed_report_is_never_attested(self):
        out=self.root/"bad.json"
        with patch.object(records,"write_json",lambda p,data:p.write_text("{}",encoding="utf-8")):
            rc,s,err=self.invoke(self.opts+["--report",str(out),"--brief"])
        self.assertEqual(rc,1)
        self.assertIn("report",err)
        self.assertEqual(s,"")
        self.assertEqual(out.read_text(),"{}")

    def test_historical_v1_bracket_uses_its_actual_model_units(self):
        source=Path(__file__).resolve().parents[1]/"examples"/"bracket.json"
        model=self.root/"bracket.dxf"
        data=json.loads(source.read_bytes())
        self.assertEqual(data["version"],1)
        dxf.save_new(dxf.build(data),model)
        for units,match in ((4,True),(1,False)):
            out=self.root/f"legacy{units}.json"
            if units!=4:
                doc=ezdxf.readfile(model)
                doc.units=units
                model=self.root/"wrong-units.dxf"
                doc.saveas(model)
            rc,s,err=self.invoke(["audit",str(source),str(model),"--brief","--report",str(out)])
            self.assertIn(rc,(0,2),err)
            brief=json.loads(s)
            self.assertIs(brief["units_match"],match)
            self.assertEqual(brief["units_match"],json.loads(out.read_bytes())["qa"]["units_mm"])
