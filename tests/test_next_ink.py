"""Alter actual DXF visual properties without changing the manifest."""
import unittest
import math
from tempfile import TemporaryDirectory
from pathlib import Path
import ezdxf
from saturncad import dxf, records
from test_v13 import job, spec, linear


class InkIntegrity(unittest.TestCase):
    def mutate(self, act):
        model=job([spec("text","t",text="PL 120",insert=[0,40],height=3),
                   spec("line","l",start=[0,0],end=[40,0]),linear("d",0,40)])
        model["entities"][-1]["dimdec"]=2
        model["layers"]["PART"]["linetype"]="DASHED"
        with TemporaryDirectory() as td:
            doc=dxf.build(model)
            self.assertTrue(records.clean(dxf.audit(doc,model)))
            act(doc,dxf.indexed(doc.modelspace()))
            out=Path(td)/"sheet.dxf"
            dxf.save_new(doc,out)
            other=ezdxf.readfile(out)
            self.assertFalse(records.clean(dxf.audit(other,model)))

    def test_turned_ink_hidden_under_same_text(self):
        for key,v in (("text_generation_flag",2),("width",.3)):
            with self.subTest(key=key):
                self.mutate(lambda doc,ids: ids["t"].dxf.set(key,v))

    def test_font_alias_stretch_or_mirror(self):
        for key,v in (("width",2.),("generation_flags",2),("oblique",30)):
            with self.subTest(key=key):
                self.mutate(lambda doc,ids: doc.styles.get(dxf.FONT_STYLE).dxf.set(key,v))

    def test_paper_title_print_width(self):
        self.mutate(lambda doc,ids: doc.layouts.get(dxf.LAYOUT).query("TEXT").first.dxf.set("width",4.))

    def test_thickness_out_of_plane(self):
        self.mutate(lambda doc,ids: ids["l"].dxf.set("thickness",5))

    def test_tilt_not_compared_to_length_tolerance(self):
        self.mutate(lambda doc,ids: ids["t"].dxf.set("extrusion",(0,math.sin(.008),math.cos(.008))))

    def test_shifted_plot_origin(self):
        self.mutate(lambda doc,ids: doc.layouts.get(dxf.LAYOUT).dxf.set("plot_origin_x_offset",20.))

    def test_rotated_ink_hidden_in_dimension_block(self):
        self.mutate(lambda doc,ids: ids["d"].get_geometry_block().query("MTEXT").first.dxf.set("invisible",1))

    def test_precision_inventory_does_not_accept_phantom_digits(self):
        self.mutate(lambda doc,ids: setattr(ids["d"].get_geometry_block().query("MTEXT").first,"text","40.004"))

    def test_paper_title_turns_with_no_string_change(self):
        self.mutate(lambda doc,ids: doc.layouts.get(dxf.LAYOUT).query("TEXT").first.dxf.set("text_generation_flag",4))

    def test_dashed_length_cannot_change_under_same_linetype_name(self):
        self.mutate(lambda doc,ids: doc.header.__setitem__("$LTSCALE",10.0))
