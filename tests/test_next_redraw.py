"""Measure the saved display against its reproduction, without saving a new model."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import ezdxf
from saturncad import cli, dimensions, dxf, records, manifest
from saturncad.inspection import inspect_drawing
from test_next_feedback import inch
from test_next_dim_reflow import work


class Redraw(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def inspect(self, job, key, mutate=None):
        path=self.root/(str(key)+".dxf")
        doc=dxf.build(job)
        if mutate:
            mutate(doc.modelspace().query('DIMENSION').first)
        dxf.save_new(doc,path)
        sha=records.digest(path)
        result=inspect_drawing(path,job=job,reflow=True)
        self.assertEqual(records.digest(path),sha)
        self.assertFalse(result['summary']['approval'])
        return result

    def test_imperial_saved_flow_does_not_fall_back_to_decimal(self):
        for length,mode,label,post in ((126,'architectural','10\'-6"',None),
                         (72,'architectural','6\'-0"',None),
                         (11.5,'architectural','11 1/2" MIN.','<>" MIN.'),
                         (6.5,'fractional','6 1/2"','<>"')):
            with self.subTest(label=label):
                r=self.inspect(inch(length,post,mode),length)
                item=r['reflow']['items'][0]
                self.assertEqual(item['before_text'],label)
                self.assertEqual(item['after_text'],label)
                self.assertEqual(item['differences'],[])
                self.assertTrue(r['reflow']['matches'])

    def test_legacy_mm_extensions_survive_save_with_original_offsets(self):
        job_path=Path(__file__).resolve().parents[1]/"examples"/"bracket.json"
        for denominator in (1,2,4):
            with self.subTest(scale=denominator):
                job=manifest.load(job_path)
                self.assertNotIn("drafting",job)
                job["sheet"]["scale_denominator"]=denominator
                result=self.inspect(job,denominator)
                self.assertTrue(result["reflow"]["matches"],result["reflow"]["counts"])
                reread=ezdxf.readfile(self.root/f"{denominator}.dxf")
                d=reread.modelspace().query("DIMENSION").first
                line=d.get_geometry_block().query("LINE").first
                self.assertEqual(line.dxf.start,d.dxf.defpoint2)
                self.assertEqual(line.dxf.end.y,d.dxf.defpoint.y)
                self.assertEqual(d.override().get("dimexo"),0)
                self.assertEqual(d.override().get("dimexe"),0)

    def test_independent_mutations_block_delivery_even_with_correct_measurement(self):
        def omit(d):
            b=d.get_geometry_block()
            b.delete_entity(b.query('LINE').first)
        def label(d):
            b=d.get_geometry_block()
            p=b.query('MTEXT').first
            p.dxf.insert=p.dxf.insert+(5,7,0)
        def arrow(d):
            b=d.get_geometry_block()
            a=b.query('INSERT').first
            a.dxf.rotation+=180
        for op in (omit,label,arrow):
            with self.subTest(change=op.__name__):
                r=self.inspect(work(),op.__name__,op)
                self.assertIn('dimension_regeneration',r['summary']['blockers'])
                self.assertFalse(r['reflow']['matches'])
                self.assertEqual(r['reflow']['items'][0]['measurement'],3600.)

    def test_reject_imperial_overridden_value(self):
        r=self.inspect(inch(18),'overridden',lambda d:setattr(d.dxf,'text','18"'))
        self.assertIn('manifest_error',r['summary']['blockers'])
        self.assertFalse(r['reflow']['matches'])

    def test_regeneration_requires_a_reviewed_job_and_same_bytes(self):
        p=self.root/'draft.dxf'
        w=work()
        dxf.save_new(dxf.build(w),p)
        with self.assertRaises(ValueError):
            inspect_drawing(p,tolerance_mm=.01,reflow=True)
        from saturncad.reflow import compare_saved
        with self.assertRaises(ValueError):
            compare_saved(p,w,"0"*64)

    def test_failed_render_never_leaves_a_measurement_override(self):
        d=dxf.build(inch(11.5)).modelspace().query('DIMENSION').first
        renderer=d.override()
        prior=d.dxf.text
        with patch.object(type(renderer),'render',side_effect=RuntimeError('interrupted')):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                dimensions.render_cache(renderer)
        self.assertEqual(d.dxf.text,prior)

    def test_native_measurement_relation_preserved_for_oblique_and_vertical_axes(self):
        for angle in (0,30,90,135):
            r=self.inspect(work(angle),'angle'+str(angle))
            self.assertTrue(r['reflow']['matches'],r['reflow'])
            self.assertEqual(r['reflow']['counts']['compared'],1)

    def test_dimension_block_colour_follows_owner_and_survives_regeneration(self):
        def colour(d):
            block=d.get_geometry_block()
            for kind in ("LINE","INSERT","MTEXT"):
                self.assertTrue(block.query(kind))
                self.assertTrue(all(e.dxf.color==0 for e in block.query(kind)))
            block.query("LINE").first.dxf.color=256
        report=self.inspect(work(90),'colour',colour)
        self.assertIn('strokes',report['reflow']['items'][0]['differences'])

    def test_cli_reports_a_hold_on_display_changes(self):
        w=work()
        path=self.root/'src.dxf'
        spec=self.root/'job.json'
        out=self.root/'evidence.json'
        records.write_json(spec,w)
        doc=dxf.build(w)
        block=doc.modelspace().query('DIMENSION').first.get_geometry_block()
        block.delete_entity(block.query('LINE').first)
        dxf.save_new(doc,path)
        args=['inspect-engineering',str(path),'--job',str(spec),'--reflow','--report',str(out)]
        try:
            status=cli.main(args)
        except SystemExit:
            self.fail('Expected an evidence record')
        self.assertEqual(status,2)
        self.assertIn('dimension_regeneration',json.loads(out.read_bytes())['summary']['blockers'])

    def test_corrupt_anonymous_geometry_prohibits_native_call(self):
        w=work()
        path=self.root/'input.dxf'
        spec=self.root/'input.json'
        records.write_json(spec,w)
        doc=dxf.build(w)
        block=doc.modelspace().query('DIMENSION').first.get_geometry_block()
        block.query('INSERT').first.dxf.rotation+=180.
        dxf.save_new(doc,path)
        sha=records.digest(path)
        args=['publish',str(spec),str(path),str(self.root/'out'),'--verify-native']
        with patch("saturncad.capabilities.installed_windows",side_effect=AssertionError("host reached")):
            r,code=cli.run(cli.parser().parse_args(args))
        self.assertEqual(code,2)
        self.assertEqual(r["status"],"dimension_regeneration")
        self.assertIn("arrows",r["regeneration"]["items"][0]["differences"])
        self.assertFalse((self.root/'out').exists())
        self.assertEqual(sha,records.digest(path))
