"""Small disk-backed probes for the benchmark. No large DXF or external process."""
import contextlib
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import geometry_stress as stress


class GeometryStressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def invoke(self, name):
        # Process limits would permanently constrain the whole discovery process.
        # Only replace the launch guard. All drawings and inspection results are real.
        path = self.root / ('独立 test ' + name)
        stdout = io.StringIO()
        with patch.object(stress, 'memory_limit', return_value='test_process'), \
                contextlib.redirect_stdout(stdout):
            code = stress.main([name, str(path)])
        result = json.loads((path/'result.json').read_bytes())
        self.assertEqual(code, result['exit_code'])
        console = json.loads(stdout.getvalue())
        self.assertEqual(code, console['exit_code'])
        if 'actual' in result:
            self.assertEqual(console['inspection_state'], result['actual']['state'])
            self.assertEqual(console['inspected'], result['actual']['inspected'])
        for file in path.iterdir():
            self.assertTrue(file.is_file())
            content = file.read_bytes()
            for token in (str(self.root), self.root.as_posix(), self.root.name, 'secret-marker'):
                self.assertNotIn(token.encode(), content)
        return path, result

    def inspect(self, name, status='match'):
        path, result = self.invoke(name)
        raw = json.loads((path/'inspection.json').read_bytes())
        if status:
            self.assertEqual(result['status'], status, result.get('mismatches'))
        self.assertEqual(result['sha256'], hashlib.sha256((path/'input.dxf').read_bytes()).hexdigest())
        self.assertEqual(result['sha256'], raw['summary']['sha256'])
        self.assertEqual(result['actual']['state'], raw['summary']['state'])
        self.assertFalse(raw['summary']['approval'])
        events = [json.loads(line) for line in (path/'events.jsonl').read_text('utf8').splitlines()]
        self.assertEqual(events[0]['expected'], result['expected'])
        self.assertEqual([e['sha256'] for e in events if e['event']=='ready'], [result['sha256']])
        self.assertEqual(result['unfinished_s'], {})
        times = result['stages_s']
        for key in ('generate', 'verify_input', 'read', 'topology', 'inspect', 'save_inspection', 'compare'):
            self.assertGreaterEqual(times[key], 0)
        self.assertGreaterEqual(result['elapsed_s'], times['inspect'])
        self.assertGreaterEqual(times['inspect'], times['read']+times['topology'])
        self.assertGreater(result['peak_rss_bytes'], 0)
        return path, result, raw

    def test_closed_catalogue_and_large_expectations_without_generation(self):
        self.assertLessEqual(max(c.count for c in stress.CASES.values()), 150000)
        for key, n, visited, semantic in (('grid-100k',100000,100000,True),
                                        ('grid-150k',150000,100000,False),
                                        ('grid-150k-full',150000,150000,True)):
            expected = stress.expected(stress.CASES[key])
            self.assertEqual(expected['model_entities'], n)
            self.assertEqual(expected['inspected'], visited)
            self.assertEqual(expected['complete'], semantic)
            self.assertEqual(expected['semantics'] is not None, semantic)
            if semantic:
                self.assertEqual(expected['semantics']['pattern_circles'], n)
            else:
                self.assertEqual(expected['limitations'], ['incomplete_topology', 'entity_budget'])
        self.assertEqual(stress.expected(stress.CASES['nested-1000'])['candidate_pairs'], 499500)
        capped = stress.expected(stress.CASES['nested-1001'])
        self.assertEqual((capped['candidate_pairs'], capped['coverage_reasons']),
                         (500000, {'max_candidates':1}))

    def test_rejects_ambiguous_unbounded_or_existing_output(self):
        dest = self.root/'fresh'
        for args in (['wild', str(dest)], ['grid-100',str(dest),'skew-100'],
                     *(['grid-100',str(dest),'--timeout',v] for v in ('0','121','-3','inf'))):
            with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()) as err:
                stress.main(args)
            self.assertEqual(caught.exception.code, 2)
            self.assertNotIn(str(dest), err.getvalue())
        self.assertFalse(dest.exists())
        dest.mkdir()
        file = self.root/'sentinel'
        file.write_bytes(b'original')
        for p in (dest, file, self.root, self.root/'missing'/'new'):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(stress.main(['grid-100', str(p)]), 2)
            self.assertNotIn(str(self.root), err.getvalue())
        self.assertFalse(list(dest.iterdir()))
        self.assertEqual(file.read_bytes(), b'original')

    def test_grid_reads_disk_and_rejects_drift(self):
        path, result, raw = self.inspect('grid-100')
        self.assertEqual(result['actual']['inspected'], 100)
        self.assertEqual(result['actual']['semantics']['pattern_circles'], 100)
        case = stress.CASES['grid-100']
        handles, fingerprint = stress.verify_input(case, path/'input.dxf')
        self.assertEqual(fingerprint, result['geometry_sha256'])
        feature, = raw['semantics']['features']
        self.assertEqual(set(feature['members']), set(handles))
        feature['members'][0] = feature['members'][1]
        self.assertFalse(stress.check_features(case, handles, raw))
        feature['members'] = handles
        feature['parameters']['pitch_mm'][0] += .5
        self.assertFalse(stress.check_features(case, handles, raw))
        altered = self.root/'altered.dxf'
        altered.write_bytes((path/'input.dxf').read_bytes().replace(b'\n48.0\n', b'\n49.0\n'))
        with self.assertRaises(ValueError):
            stress.verify_input(case, altered)

    def test_skew_control_same_diameter_different_ticks(self):
        fingerprints = set()
        for name, step in (('skew-100',1000003),('control-100',1000004)):
            path, result, raw = self.inspect(name)
            fingerprints.add(result['geometry_sha256'])
            tags = list(stress.circle_tags(path/'input.dxf'))
            self.assertEqual(float(tags[-1][10])-float(tags[0][10]), 99*step)
            self.assertEqual(float(tags[-1][20])-float(tags[0][20]), -99)
            self.assertEqual(result['actual']['candidate_pairs'], 0)
            p = raw['semantics']['features'][0]['parameters']
            self.assertAlmostEqual(p['pitch_mm'][0], math.hypot(step,1)*.00001)
            self.assertAlmostEqual(p['radius_mm'], 3)
            self.assertEqual(p['count'], 100)
        self.assertEqual(len(fingerprints), 2)

    def test_real_split_result_is_scored_against_both_banks(self):
        for name in ('split-wide','split-narrow'):
            path, result, raw = self.inspect(name, status=None)
            self.assertEqual(result['expected']['semantics']['by_kind'], {'hole_array':2})
            tags = list(stress.circle_tags(path/'input.dxf'))
            ids = [e[5].decode('ascii') for e in tags]
            target = {frozenset(h for i,h in enumerate(ids) if (i%40 < 20)==side)
                      for side in (True, False)}
            found = {frozenset(f['members']) for f in raw['semantics']['features']}
            if name == 'split-wide':
                self.assertEqual(found, target)
            self.assertEqual(result['status'], 'match' if target == found else 'mismatch')
            self.assertEqual(result['exit_code'], int(target != found))
            self.assertEqual('geometric_evidence' in result['mismatches'], target != found)

    def test_overlap_and_truncated_prefix_are_distinct(self):
        _, full, original = self.inspect('overlap')
        _, cut, limited = self.inspect('cut-99')
        self.assertEqual(full['geometry_sha256'], cut['geometry_sha256'])
        self.assertEqual(full['actual']['state'], 'failed')
        self.assertEqual(full['actual']['by_code'], {'boundary_intersection':2})
        points = [f['at'] for f in original['topology']['findings']]
        self.assertEqual(sorted(p[1] for p in points), [64-math.sqrt(5),64+math.sqrt(5)])
        self.assertEqual(cut['actual']['state'], 'incomplete')
        self.assertEqual(cut['actual']['inspected'], 99)
        self.assertEqual(cut['actual']['candidate_pairs'], 0)
        for key in ('semantics','datums','audit'):
            self.assertIsNone(limited[key])
            self.assertNotIn(key, cut['stages_s'])

    def test_different_budget_counters(self):
        _, nested, _ = self.inspect('nested-100')
        self.assertEqual(nested['actual']['candidate_pairs'], 4950)
        _, guides, _ = self.inspect('guides-257')
        self.assertEqual(guides['actual']['semantics']['limits'], {'guide_probes':1000})
        self.assertEqual(guides['actual']['semantics']['pattern_circles'], 1000)
        _, dup, raw = self.inspect('duplicates-1001')
        self.assertEqual(dup['actual']['findings_dropped'], 1)
        self.assertEqual(len(raw['topology']['findings']), 1000)
        self.assertEqual(dup['actual']['by_code'], {'duplicate':1001})

    def test_error_has_sanitized_stack_and_partial_timing(self):
        def broken(run):
            run.enter('probe')
            raise ValueError(f'secret-marker {self.root}')
        with patch.object(stress, 'benchmark', broken):
            _, result = self.invoke('grid-100')
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['exception'], 'ValueError')
        self.assertEqual(result['stack'][0][0], 'broken')
        self.assertIn('probe', result['unfinished_s'])
        self.assertNotIn('actual', result)

    def test_watchdog_records_timeout_without_killing_test_runner(self):
        run = stress.Run(self.root, 'grid-100', 1, io.StringIO())
        run.enter('topology')
        run.start -= 2
        def stop(code):
            raise SystemExit(code)
        with patch.object(stress, 'os', SimpleNamespace(_exit=stop)), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exit_:
            stress.supervise(run, threading.Event())
        self.assertEqual(exit_.exception.code, 124)
        data = json.loads((self.root/'result.json').read_bytes())
        self.assertIn('topology', data['unfinished_s'])
        self.assertEqual(data['status'], 'timeout')
        self.assertNotIn('actual', data)

    def test_memory_guard_failure_is_not_a_completed_inspection(self):
        with patch.object(stress, 'benchmark', side_effect=MemoryError('secret-marker')):
            path, result = self.invoke('grid-100')
        self.assertEqual((result['status'], result['exit_code']), ('memory_limit', 125))
        self.assertEqual(result['exception'], 'MemoryError')
        self.assertFalse((path/'inspection.json').exists())
        self.assertNotIn('actual', result)

    def test_json_evidence_is_exclusive(self):
        path = self.root/'first.json'
        stress.save(path, {'original': True})
        original = path.read_bytes()
        with self.assertRaises(FileExistsError):
            stress.save(path, {})
        self.assertEqual(path.read_bytes(), original)

    def test_portable_timer_restores_existing_profiler(self):
        def target():
            return 1
        run = stress.Run(self.root, 'grid-100', 1, io.StringIO())
        old = sys.getprofile()
        proxy = SimpleNamespace(setprofile=sys.setprofile, getprofile=sys.getprofile)
        with patch.object(stress, 'sys', proxy), stress.measure(run, {'probe':target}):
            target()
        self.assertIs(sys.getprofile(), old)
        self.assertIn('probe', run.times)
        self.assertFalse(run.active)
