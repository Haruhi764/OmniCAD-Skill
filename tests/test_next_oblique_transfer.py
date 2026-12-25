"""File transfer and negative probes. No simulation of an AutoCAD approval."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf

from saturncad import oblique_transfer as tx, records


class TransferTests(unittest.TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work=Path(td.name)/"new"
        self.src=Path(td.name)/"平面 原件.dxf"
        doc=ezdxf.new("R2018",units=4)
        dim=doc.modelspace().add_linear_dim(base=(0,12),p1=(0,0),p2=(25,0),dimstyle="Standard",
                 override={"dimdec":2,"dimexe":1.25,"dimexo":0.625,"dimtxt":2.5})
        dim.render()
        doc.saveas(self.src)
        self.h=dim.dimension.dxf.handle
        self.contract=dict(source_sha256=records.digest(self.src),insunits=4,tolerance=1e-7,
                           probe_height=3.5,dimensions=[dict(handle=self.h,direction_deg=65,
                                                            max_extension=24,expected=25)])

    def test_bound_script_does_not_launch_and_cannot_overwrite(self):
        out=tx.stage(self.src,self.contract,self.work)
        self.assertFalse(out["cad_executed"])
        self.assertEqual(records.digest(self.src),records.digest(self.work/"input.dxf"))
        body=(self.work/"apply.scr").read_text()
        self.assertIn('(getvar "INSUNITS") 4',body)
        self.assertIn('65.000000000000',body)
        self.assertEqual(body.count('_.QSAVE'),1)
        self.assertEqual(body.count('_.DIMEDIT'),1)
        self.assertNotIn("QSAVE",(self.work/"reopen.scr").read_text())
        with self.assertRaises(FileExistsError):
            tx.stage(self.src,self.contract,self.work)
        with self.assertRaises(FileNotFoundError):
            tx.verify(self.src,self.contract,self.work)

    def test_wrong_job_or_unbounded_or_invalid_input_leaves_no_folder(self):
        for where,key,val in ((0,"insunits",1),(0,"source_sha256","0"*64),(1,"expected",25.1),
                              (1,"handle",'CA")(test'),(1,"max_extension",10),
                              (0,"probe_height",2.5),(1,"direction_deg",0),(1,"direction_deg",True),
                              (0,"dimensions",self.contract["dimensions"]*2)):
            with self.subTest(key=key,val=val):
                config=copy.deepcopy(self.contract)
                (config["dimensions"][0] if where else config)[key]=val
                with self.assertRaises(ValueError):
                    tx.stage(self.src,config,self.work)
                self.assertFalse(self.work.exists())

    def test_wrong_cache_and_locked_dimension_rejected(self):
        doc=ezdxf.readfile(self.src)
        doc.layers.get("0").lock()
        doc.saveas(self.src)
        self.contract["source_sha256"]=records.digest(self.src)
        with self.assertRaisesRegex(ValueError,"editable"):
            tx.stage(self.src,self.contract,self.work)
        doc.layers.get("0").unlock()
        doc.entitydb[self.h].get_geometry_block().query("MTEXT").first.text="26"
        doc.saveas(self.src)
        self.contract["source_sha256"]=records.digest(self.src)
        with self.assertRaisesRegex(ValueError,"display"):
            tx.stage(self.src,self.contract,self.work)

    def test_correct_direction_without_full_extensions_does_not_pass(self):
        dim=ezdxf.readfile(self.src).entitydb[self.h]
        block=dim.get_geometry_block()
        for edge in block.query("LINE"):
            a,b=edge.dxf.start,edge.dxf.end
            if abs(a.x-b.x)<1e-6:
                edge.dxf.start=(a.x,.625)
                edge.dxf.end=(a.x,13.25)
        self.assertTrue(tx._directions(dim,90,20,1e-7)[1])
        self.assertFalse(tx._directions(dim,65,20,1e-7)[1])
        edge=next(e for e in block.query("LINE") if abs(e.dxf.start.x-e.dxf.end.x)<1e-6)
        edge.dxf.start=(edge.dxf.start.x,11)
        self.assertFalse(tx._directions(dim,90,20,1e-7)[1])

    def test_repeated_source_files_are_not_reopen_proof(self):
        tx.stage(self.src,self.contract,self.work)
        # The format prefix alone proves nothing. Reusing inputs must fail.
        (self.work/"candidate.dwg").write_bytes(b"AC1032-negative-fixture")
        for name in ("before","opened","proof"):
            records.copy_new(self.src,self.work/(name+".dxf"))
        result=tx.verify(self.src,self.contract,self.work)
        self.assertEqual(result["state"],"failed")
        self.assertEqual(len(result["findings"]),3)
        self.assertFalse(result["full_drawing_approval"])
        self.assertFalse(result["standalone_oblique_dxf"])
        (self.work/"apply.scr").write_text("unexpected")
        with self.assertRaisesRegex(ValueError,"differ"):
            tx.verify(self.src,self.contract,self.work)
