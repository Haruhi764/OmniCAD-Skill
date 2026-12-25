"""Qualification counterexamples for verified rollback and technical evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from types import SimpleNamespace

import ezdxf

from saturncad import acceptance, cli, dxf, update
from test_update import bundle
from test_v13 import job, spec


class Qualification(TestCase):
    def test_tampered_generation_is_not_launched_or_reactivated(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with mock.patch.object(update,"version",return_value="1.3.0"), mock.patch.object(update,"prepare"), \
                    mock.patch.object(update,"health") as health:
                first=update.install(root,*bundle(root,"1.4.0rc1"),"v1.4.0rc1",confirmed=True)["active"]
                second=update.install(root,*bundle(root,"1.4.0rc2"),"v1.4.0rc2",confirmed=True)["active"]
                path=update.generation(root,first)
                (path/"skill/SKILL.md").write_text("changed",encoding="utf8")
                health.reset_mock()
                with self.assertRaisesRegex(ValueError,"integrity changed"):
                    update.rollback(root,confirmed=True)
                health.assert_not_called()
                self.assertEqual(update.state(root)["active"],second)

    def test_audit_does_not_bind_replaced_dxf_to_old_findings(self):
        work=job([spec("line","A",start=[0,0],end=[10,0])])
        with TemporaryDirectory() as temp:
            path=Path(temp)/"sample.dxf"
            dxf.save_new(dxf.build(work),path)
            original=dxf.audit
            def race(doc,job):
                proof=original(doc,job)
                path.write_bytes(b"replacement")
                return proof
            with mock.patch.object(dxf,"audit",side_effect=race):
                with self.assertRaisesRegex(ValueError,"changed during audit"):
                    cli.report(work,path)

    def test_acceptance_refuses_file_switch_between_checks(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/"sample.dxf"
            baseline=ezdxf.new()
            baseline.units=4
            baseline.modelspace().add_line((0,0),(2,0))
            dxf.save_new(baseline,path)
            def replace(*args):
                baseline.units=1
                baseline.saveas(path)
                return {"rows":[]}
            with mock.patch.object(acceptance.oqa,"inspect",side_effect=replace):
                with self.assertRaisesRegex(ValueError,"changed during acceptance"):
                    acceptance.evaluate(path,"civil",{"roles":{},"model_units":4},target="dxf")

    def test_dead_owner_can_be_archived_but_live_owner_cannot(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            marker=root/".update-lock"
            marker.write_text("123",encoding="ascii")
            with mock.patch.object(update,"process_exists",return_value=True):
                with self.assertRaisesRegex(ValueError,"still running"):
                    update.recover_lock(root,123,confirmed=True)
            with mock.patch.object(update,"process_exists",return_value=False):
                result=update.recover_lock(root,123,confirmed=True)
            self.assertEqual((root/result["archived_marker"]).read_text(),"123")
            with update.lock(root):
                self.assertTrue(marker.is_file())
