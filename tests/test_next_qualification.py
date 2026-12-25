"""Check that the speed report cannot select only faster or incompatible runs."""
from copy import deepcopy
from pathlib import Path
import unittest
from scripts.paired_qualification import summarize,snapshot


class Paired(unittest.TestCase):
    def rows(self):
        return [dict(case="audit:10000:1",attempts=1,failures=0,times_s=[seconds],errors=[],
                     cpu_s=[seconds/2],variant=k,result_hashes=["one"])
                for k,seconds in zip("ABBABAAB",[4.,1.,2.,4.,4.,5.,1.,3.])]

    def test_all_pairs_count_even_when_slower(self):
        report=summarize(self.rows())
        self.assertEqual(report["paired_ratios"],[4.,2.,1.25,1./3.])
        self.assertEqual(report["A"]["seconds"],dict(median=4.,p95=5.,worst=5.))
        self.assertEqual(report["B"]["seconds"],dict(median=2.5,p95=4.,worst=4.))

    def test_cannot_discard_or_relabel(self):
        with self.assertRaises(ValueError):
            summarize(self.rows()[:-1])
        for field,value in dict(result_hashes=["two"],variant="A",failures=1,font="other",
                                errors=["OOM"],times_s=[0],attempts=2,case="plan:10000:1").items():
            with self.subTest(key=field),self.assertRaises(ValueError):
                r=deepcopy(self.rows())
                r[-1][field]=value
                summarize(r)

    def test_source_digest_has_no_path(self):
        src=snapshot(Path(__file__).resolve().parents[1])
        self.assertIn("omni_gb_standards.json",src["files"])
        self.assertFalse(any(Path(f).is_absolute() for f in src["files"]))
        self.assertEqual(len(src["source"]),64)

    def test_timings_must_be_finite(self):
        for value in (float('inf'),float('nan')):
            with self.subTest(value=value),self.assertRaises(ValueError):
                rows=self.rows()
                rows[-2]['times_s']=[value]
                summarize(rows)

    def test_frozen_interleaved_comparison_can_be_recalculated(self):
        import json
        root=Path(__file__).resolve().parents[1]
        report=json.loads((root/'references'/'paired-results.json').read_bytes())
        self.assertEqual(len(report["cases"]),8)
        for label,saved in report["cases"].items():
            with self.subTest(case=label):
                self.assertEqual(summarize(saved["observations"]),saved)
