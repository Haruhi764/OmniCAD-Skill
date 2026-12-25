"""Names and coordinates can survive even when the actual plot changes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import ezdxf
from saturncad import dxf, manifest, records


class PrintContract(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)
        self.job=manifest.load(Path(__file__).resolve().parents[1]/'examples/bracket.json')

    def check(self,kind,modify,expected=False):
        doc=dxf.build(self.job)
        page=doc.layouts.get(dxf.LAYOUT)
        v=next(e for e in page.query('VIEWPORT') if e.dxf.layer==dxf.VIEW_LAYER)
        modify(doc,page,v)
        path=self.out/(kind+'.dxf')
        dxf.save_new(doc,path)
        report=dxf.audit(ezdxf.readfile(path),self.job)
        self.assertEqual((report['audit_errors'],report['audit_fixes']),(0,0))
        self.assertIs(records.clean(report),expected,kind)
        if not expected:
            self.assertTrue(report["layers_bad"] or report["sheet_errors"] or report["entity_errors"])

    def test_visually_different_plots_cannot_hide_behind_matching_names(self):
        def override(attribute,value):
            def modify(d,p,v):
                options=d.layers.get('OBJECT').get_vp_overrides()
                getattr(options,"set_"+attribute)(v.dxf.handle,value)
                options.commit()
            return modify
        def clip(bit):
            def modify(d,p,v):
                v.dxf.flags |= bit
            return modify
        cases={
            'front_clip':clip(2),'back_clip':clip(4),
            'vp_dark':override('color',1),'vp_wide':override('lineweight',100),
            'vp_alpha':override('transparency',.9),'vp_type':override('linetype','CENTER'),
            'vp_rgb':override('rgb',(255,255,255)),
            'object_alpha':lambda d,p,v:setattr(d.layers.get('OBJECT'),'transparency',.85),
            'dash_invert':lambda d,p,v:d.linetypes.get('CENTER').setup_pattern([30,4,-4,18,-4]),
            'continuous_dashed':lambda d,p,v:d.linetypes.get('CONTINUOUS').setup_pattern([8,4,-4]),
            'frame_wide':lambda d,p,v:setattr(d.layers.get('_SATURNCAD_FRAME').dxf,'lineweight',211),
            'text_hidden':lambda d,p,v:setattr(p.query('TEXT').first,'transparency',.9),
            'text_white':lambda d,p,v:setattr(p.query('TEXT').first,'rgb',(255,255,255)),
            'frame_dash':lambda d,p,v:setattr(p.query('LWPOLYLINE').first.dxf,'linetype','DASHED'),
            'tilted_divider':lambda d,p,v:setattr(p.query('LINE').first.dxf,'extrusion',(0,1,0)),
        }
        for kind,op in cases.items():
            with self.subTest(kind=kind):
                self.check(kind,op)

    def test_nonprinting_flags_and_inactive_definitions_preserve_review(self):
        def edit(doc,page,v):
            v.dxf.flags |= 32
            doc.linetypes.get('DASHED').setup_pattern([32,24,-8])
            doc.layers.add('OTHER')
            opts=doc.layers.get('OTHER').get_vp_overrides()
            opts.set_color(v.dxf.handle,2)
            opts.commit()
        self.check('control',edit,True)

    def test_model_overrides_are_not_skipped_for_lines_and_circles(self):
        for layer in ('axis','hole-left'):
            for field,value in [('invisible',1),('ltscale',2.),('linetype','DASHED'),('lineweight',200),
                                ('thickness',1),('true_color',0),('color',1),('transparency',0x02000080)]:
                with self.subTest(entity=layer,field=field):
                    def change(d,p,v):
                        setattr(dxf.indexed(d.modelspace())[layer].dxf,field,value)
                    self.check(layer+field,change)
