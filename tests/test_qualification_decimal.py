"""A fractional dimension must survive a cache rebuild with DXF DIMRND=0."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from saturncad import dimensions, dxf, records, reflow
from test_next_dim_reflow import work, round_trip, fingerprint


def sample(kind="linear_dimension", display="m", precision=4):
    design = work(90)
    design.update(units="mm", display_units=display)
    design["sheet"].update(scale_denominator=1, view_center=[100,100])
    spec = design["entities"][0]
    spec.update(type=kind, start=[0,0], end=[0,200], expected=200, base=[-24,0],
                dimdec=precision)
    if kind=="aligned_dimension":
        del spec["angle"]
    return design


class DecimalRebuild(TestCase):
    def test_model_dimensions_and_rendered_fraction_survive_preflight(self):
        with TemporaryDirectory() as folder:
            for kind in ("linear_dimension","aligned_dimension"):
                for unit, digits, label in (("m",4,"0.2"),("in",4,"7.874"),("ft",5,"0.65617"),
                                            ("in",2,"7.87"),("in",0,"8")):
                    with self.subTest(kind=kind,unit=unit,digits=digits):
                        design = sample(kind,unit,digits)
                        p=Path(folder)/f"{kind}-{unit}-{digits}.dxf"
                        dxf.save_new(dxf.build(design),p)
                        original=p.read_bytes()
                        data=reflow.preflight(p,design,records.digest(p))
                        self.assertEqual(original,p.read_bytes())
                        row,=data["items"]
                        self.assertEqual(row['measurement'],200)
                        self.assertEqual(row['before_text'],label)
                        self.assertEqual(row['after_text'],label)
                        self.assertTrue(data["matches"],row)

    def test_explicit_zero_preserved_without_mutating_nonzero_table_entry(self):
        doc=round_trip(dxf.build(sample()))
        d=doc.modelspace().query("DIMENSION")[0]
        table=doc.dimstyles.get(d.dxf.dimstyle)
        table.dxf.dimrnd=.25
        style=d.override()
        style["dimrnd"]=0.
        style.commit()
        before=fingerprint(d)
        for _ in range(2):
            dimensions.render_cache(d.override())
            self.assertEqual(fingerprint(d),before)
            self.assertEqual(d.dxf.text,"<>")
            self.assertEqual(table.dxf.dimrnd,.25)
            self.assertEqual(d.override().dimstyle_attribs["dimrnd"],0.)
            self.assertEqual(dimensions.cached_linear_measurement(d),.2)

    def test_an_unrounded_legacy_style_is_not_edited_on_the_next_save(self):
        doc=round_trip(dxf.build(sample()))
        d=doc.modelspace().query("DIMENSION")[0]
        table=doc.dimstyles.get(d.dxf.dimstyle)
        self.assertEqual(table.dxf.dimrnd,0.)
        self.assertNotIn("dimrnd",d.override().dimstyle_attribs)
        dims=table.dxfattribs()
        ref=fingerprint(d)
        dimensions.render_cache(d.override())
        self.assertEqual(dims,table.dxfattribs())
        again=round_trip(doc).entitydb[d.dxf.handle]
        self.assertEqual(fingerprint(again),ref)
        self.assertNotIn("dimrnd",again.override().dimstyle_attribs)

    def test_real_rounding_increment_does_not_get_silently_removed(self):
        doc=round_trip(dxf.build(sample()))
        d=doc.modelspace().query("DIMENSION")[0]
        s=d.override()
        s["dimrnd"]=.25
        s.commit()
        dimensions.render_cache(s)
        self.assertEqual(d.override().get("dimrnd"),.25)
        self.assertIsNone(dimensions.cached_linear_measurement(d))
        self.assertEqual(d.get_geometry_block().query("MTEXT")[0].plain_text(),"0.25")
        self.assertFalse(records.clean(dxf.audit(doc,sample())))

    def test_preflight_still_rejects_cached_zero_and_keeps_evidence(self):
        with TemporaryDirectory() as folder:
            design=sample()
            doc=dxf.build(design)
            d=doc.modelspace().query("DIMENSION")[0]
            d.get_geometry_block().query("MTEXT")[0].text="0"
            path=Path(folder)/"错误显示.dxf"
            dxf.save_new(doc,path)
            original=path.read_bytes()
            data=reflow.preflight(path,design,records.digest(path))
            row,=data["items"]
            self.assertFalse(data["matches"])
            self.assertIn("invalid_saved_measurement",row["differences"])
            self.assertEqual(row["after_text"],"0.2")
            self.assertEqual(path.read_bytes(),original)
