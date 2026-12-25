"""Build and verify the public two-round engineering benchmark table (stdlib only)."""
from __future__ import annotations

import argparse
import ast
import csv
from dataclasses import dataclass
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics
import sys


@dataclass(frozen=True)
class Pair:
    batch: str
    kind: str
    n: int
    reps: int

    @property
    def case(self):
        return f'{self.kind}:{self.n}:{self.reps}'

    @property
    def sources(self):
        if self.batch == 'B':
            return 'base-paired-b', 'after-print-b'
        special = self.kind == 'hatch' and self.n == 4096
        return ('base-limit' if special else 'base-01'), 'next-final-a'

    @property
    def primary(self):
        return self.batch == 'B' or self.kind in ('plan', 'audit', 'hatch')


KERNELS = [
    ('plan', 1000, 7), ('plan', 10000, 5), ('audit', 1000, 7), ('audit', 10000, 5),
    ('hatch', 100, 9), ('hatch', 1000, 7), ('hatch', 2000, 5), ('hatch', 4096, 5),
]
REPEATED = [
    ('startup', 0, 11), ('roundtrip', 100, 7), ('roundtrip', 1000, 5),
    ('roundtrip', 10000, 5), ('roundtrip', 100000, 3),
]
PAIRS = [Pair('A', *args) for args in KERNELS + REPEATED] + [Pair('B', *args) for args in REPEATED]
SIDES = ('base', 'next')
META = ('os', 'python', 'ezdxf', 'font')
RAW = ('attempts', 'failures', 'times_s', 'cpu_s', 'setup_highwater_mib',
       'peak_process_mib', 'result_hashes', 'result_sample', *META)
STATS = ('median_s', 'p95_s', 'worst_s', 'cpu_median_s', 'cpu_p95_s', 'cpu_worst_s')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def compact(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True, allow_nan=False)


def fingerprint(value):
    # Same serialization as engineering_bench.fingerprint, including JSON spaces.
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def nonnegative(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def statistics_s(series):
    if not series:
        return None, None, None
    ordered = sorted(series)
    return statistics.median(ordered), ordered[math.ceil(.95 * len(ordered)) - 1], ordered[-1]


def sample_value(text):
    # The runner retains at most 250 characters of Python repr. Only publish
    # its complete, simple benchmark literals, without arbitrary paths or logs.
    require(isinstance(text, str) and len(text) <= 250, 'invalid result preview')
    if not text or len(text) == 250:
        return None
    require(re.fullmatch(r"[A-Za-z0-9_ ,:'\[\]{}]+", text), 'unsupported result preview')
    try:
        value = ast.literal_eval(text)
    except (SyntaxError, ValueError):
        raise ValueError('unreadable result preview') from None
    require(type(value) in (int, list), 'unexpected result type')
    return value


def side_stats(pair, raw):
    """Check successful-only arrays before computing statistics in original units."""
    attempts, failed = raw['attempts'], raw['failures']
    require(type(attempts) is int and attempts == pair.reps, 'attempts disagree with case')
    require(type(failed) is int and 0 <= failed <= attempts, 'invalid failure count')
    count = attempts - failed
    times = raw['times_s']
    require(isinstance(times, list) and len(times) == count and
            all(nonnegative(t) and t > 0 for t in times), 'invalid wall series')
    require(isinstance(raw['os'], str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', raw['os']),
            'invalid platform label')
    if pair.kind == 'startup':
        require(all(raw[k] is None for k in RAW if k not in ('os','attempts','failures','times_s')),
                'startup contains unmeasured fields')
    else:
        cpu = raw['cpu_s']
        require(isinstance(cpu, list) and len(cpu) == count and all(map(nonnegative, cpu)),
                'invalid CPU series')
        for name in META[1:]:
            require(isinstance(raw[name], str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+-]*', raw[name]),
                    'invalid runtime or font label')
        before, peak = raw['setup_highwater_mib'], raw['peak_process_mib']
        require(all(x is None or nonnegative(x) for x in (before, peak)) and
                (before is None or peak is None or peak >= before), 'invalid high-water mark')
        hashes = raw['result_hashes']
        require(isinstance(hashes, list) and all(isinstance(h, str) and
                re.fullmatch('[0-9a-f]{64}', h) for h in hashes) and hashes == sorted(set(hashes))
                and len(hashes) <= count and bool(hashes) == bool(count), 'invalid fingerprint set')
        if raw['result_sample'] is not None:
            require(fingerprint(raw['result_sample']) in hashes, 'preview differs from result fingerprint')
    values = statistics_s(times) + statistics_s(raw['cpu_s'])
    return dict(raw, samples=count, **dict(zip(STATS, values, strict=True)))


def read_side(root, folder, pair):
    # No file names from CSV or directory scans. Read only the fixed case matrix.
    path = root / folder / f'{pair.kind}-{pair.n}.json'
    require(all(not p.is_symlink() and not getattr(p, 'is_junction', lambda: False)()
                for p in (root, path.parent, path)), 'linked evidence path')
    require(path.is_file() and path.stat().st_size <= 65536, f'{folder}/{path.name}: missing or oversized')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        require(data['case'] == pair.case, 'case identifier mismatch')
        require(isinstance(data['errors'], list) and len(data['errors']) == data['failures'],
                'errors and failures disagree')
        raw = {k: data.get(k) for k in RAW}
        if pair.kind != 'startup':
            require(all(k in data for k in RAW), 'missing runner field')
            raw['result_sample'] = sample_value(data['result_sample'])
        checked = side_stats(pair, raw)
        for field in ('median','p95','worst'):
            require(data.get(field) == checked[field+'_s'], f'incorrect runner {field}')
        return checked
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError(f'{folder}/{path.name}: {exc}') from None


def result_status(pair, base, new):
    if pair.kind == 'startup':
        return 'not_measured'
    first, second = base['result_hashes'], new['result_hashes']
    if not first or not second:
        return 'missing'
    if len(first) > 1 or len(second) > 1:
        return 'unstable'
    return 'match' if first == second else 'different'


def cell(value):
    if value is None:
        return ''
    return value if isinstance(value, str) else compact(value)


def comparison(pair, base, new):
    outcome = result_status(pair, base, new)
    same_env = all(base[k] == new[k] for k in META)
    usable = (not base['failures'] and not new['failures'] and same_env and
              outcome in ('match', 'not_measured'))
    a, b = base['median_s'], new['median_s']
    fields = dict(batch=pair.batch, role='primary' if pair.primary else 'context',
                  order='base_then_next' if pair.batch == 'A' else 'next_then_base',
                  workload=pair.kind, size=pair.n, case=pair.case,
                  base_median_s=a, next_median_s=b,
                  speedup=a/b if usable else None, change_pct=100*(b/a-1) if usable else None,
                  result_status=outcome, recorded_env_match=same_env)
    for key in ('samples', 'attempts', 'failures', 'p95_s', 'worst_s', 'peak_process_mib',
                'setup_highwater_mib', 'cpu_median_s', 'cpu_p95_s', 'cpu_worst_s',
                'times_s', 'cpu_s', 'result_hashes', 'result_sample', *META):
        for side, record in zip(SIDES, (base, new)):
            fields[side+'_'+key] = record[key]
    for side, folder in zip(SIDES, pair.sources):
        fields[side+'_source'] = f'{folder}/{pair.kind}-{pair.n}.json'
    row = {k: cell(v) for k, v in fields.items()}
    row['row_sha256'] = fingerprint(row)
    return row


def from_evidence(root):
    return [comparison(p, *(read_side(root, folder, p) for folder in p.sources)) for p in PAIRS]


def csv_side(row, prefix, pair):
    raw = {}
    for key in RAW:
        value = row[prefix+'_'+key]
        raw[key] = None if value == '' else value if key in META else json.loads(value)
    return side_stats(pair, raw)


def check_row(actual, expected):
    require(actual.keys() == expected.keys(), 'wrong CSV columns')
    for field, value in expected.items():
        require(actual[field] == value, f"{expected['batch']} {expected['case']}: check {field}")


def verify_stream(stream, source=None):
    reader = csv.DictReader(stream, strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
            'empty or duplicate CSV header')
    by_key = {}
    for row in reader:
        require(None not in row and None not in row.values(), 'wrong CSV field count')
        key = row['batch'], row['case']
        require(key not in by_key, 'duplicate comparison')
        by_key[key] = row
    require(set(by_key) == {(p.batch, p.case) for p in PAIRS}, 'wrong batch/case matrix')
    verified = []
    for i, p in enumerate(PAIRS):
        row = by_key[p.batch, p.case]
        calculated = comparison(p, *(csv_side(row, side, p) for side in SIDES))
        check_row(row, calculated)
        if source is not None:
            check_row(row, source[i])
        verified.append(calculated)
    return verified


def encode(rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def build(root, output):
    require(output.suffix.lower() == '.csv', 'choose a new .csv file')
    rows = from_evidence(root)
    text = encode(rows)
    verify_stream(io.StringIO(text), rows)
    with output.open('x', encoding='utf8', newline='') as file:
        file.write(text)
    return rows


def verify(path, root=None):
    require(path.is_file() and path.stat().st_size <= 2**20, 'missing or oversized CSV')
    original = from_evidence(root) if root is not None else None
    with path.open(encoding='utf-8-sig', newline='') as file:
        return verify_stream(file, original)


def self_test(rows):
    """Exercise the release matrix and reject damaged copies, entirely in memory."""
    require(statistics_s([8, 1, 7, 4]) == (5.5, 8, 8), 'even median')
    require(statistics_s(range(1, 21)) == (10.5, 19, 20), 'nearest-rank P95')
    require(statistics_s([0., 0., 1.]) == (0., 1., 1.), 'zero CPU sample')
    require(statistics_s([]) == (None, None, None), 'empty sample')
    require(len(rows) == 18 and sum(r['role']=='primary' for r in rows) == 13, 'pair count')
    require(sum(int(r[s+'_attempts']) for r in rows for s in SIDES) == 224, 'attempt count')
    require(all(r['base_cpu_s'] == r['next_cpu_s'] == r['base_peak_process_mib'] ==
                r['next_peak_process_mib'] == '' and r['result_status']=='not_measured'
                for r in rows if r['workload']=='startup'), 'startup missing values')
    require(next(r for r in rows if r['size']=='4096')['base_source']=='base-limit/hatch-4096.json',
            '4096 source')
    require(all(r['base_source'].startswith('base-paired-b/') and
                r['next_source'].startswith('after-print-b/') for r in rows if r['batch']=='B'),
            'reverse run mapping')

    # In-memory negative controls only. Never export a rate for partial trials,
    # unequal summaries, internal variation, or different recorded environments.
    pair = PAIRS[0]
    baseline = csv_side(rows[0], 'base', pair)
    partial = {k: baseline[k] for k in RAW}
    partial.update(times_s=[], cpu_s=[], failures=pair.reps, result_hashes=[], result_sample=None)
    absent = comparison(pair, baseline, side_stats(pair, partial))
    require(absent['next_median_s'] == absent['speedup'] == absent['change_pct'] == '' and
            absent['result_status'] == 'missing', 'failed attempts treated as successes')
    for change, status in (({'result_hashes':['0'*64]}, 'different'),
                           ({'result_hashes':['0'*64, '1'*64]}, 'unstable'),
                           ({'python':'unmatched'}, 'match')):
        out = comparison(pair, baseline, dict(baseline, **change))
        require(not out['speedup'] and out['result_status'] == status, 'unsafe comparison')

    def reject(bad):
        try:
            verify_stream(io.StringIO(encode(bad)))
        except ValueError:
            return
        raise ValueError('accepted corrupt CSV')

    reject(rows[:-1])
    reject(rows+[rows[0]])
    for key, replacement in (('base_median_s', '0'), ('next_p95_s','0'), ('speedup','12345'),
                             ('base_cpu_s','[]'), ('next_failures','1'), ('next_attempts','-1'),
                             ('next_result_hashes',compact(['0'*64])), ('base_peak_process_mib','-1'),
                             ('next_worst_s','-1'), ('base_cpu_p95_s','-1'), ('base_cpu_worst_s','-1'),
                             ('order','next_then_base'), ('role','context'), ('result_status','missing'),
                             ('base_times_s','[NaN]'), ('base_source','base-limit/hatch-4096.json')):
        bad = dict(rows[0], **{key:replacement})
        # Re-seal the altered row: recomputation must still catch it.
        del bad['row_sha256']
        bad['row_sha256'] = fingerprint(bad)
        reject([bad, *rows[1:]])
    # No statistic changes here. The independent checksum still covers sample order.
    times = json.loads(rows[0]['base_times_s'])
    if times != times[::-1]:
        reject([dict(rows[0], base_times_s=compact(times[::-1])), *rows[1:]])
    print('Self-test passed: matrix, missing data, recomputation and corruption checks.')


def report(rows, table):
    attempts = sum(int(row[s+'_attempts']) for row in rows for s in SIDES)
    failures = sum(int(row[s+'_failures']) for row in rows for s in SIDES)
    issues = [r for r in rows if not r['speedup']]
    print(f'{len(rows)} pairs, {attempts} attempts, {failures} failures, '
          f'{len(issues)} non-comparable pairs')
    if table:
        print('batch case                   base_s       next_s     change   result')
    for r in rows:
        if table and r['speedup']:
            print(f"{r['batch']:5} {r['case']:19} {float(r['base_median_s']):10.6f} "
                  f"{float(r['next_median_s']):11.6f} {float(r['change_pct']):+8.2f}%   {r['result_status']}")
        if not r['speedup']:
            print('Check failures, environment or results:', r['batch'], r['case'], r['result_status'])
    return int(bool(issues))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('build', help='read the five runner directories and create a new CSV')
    export.add_argument('evidence', type=Path)
    export.add_argument('output', type=Path)
    check = commands.add_parser('verify', help='recalculate CSV and optionally compare runner JSON')
    check.add_argument('csv', type=Path)
    check.add_argument('--evidence', type=Path)
    check.add_argument('--table', action='store_true')
    commands.add_parser('self-test', help='check a published CSV and exercise rejection paths').add_argument(
        'csv', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'build':
            return report(build(args.evidence, args.output), False)
        rows = verify(args.csv, getattr(args, 'evidence', None))
        if args.command == 'self-test':
            self_test(rows)
        return report(rows, getattr(args, 'table', False))
    except OSError as exc:
        print(f'Benchmark I/O error: {type(exc).__name__}', file=sys.stderr)
    except (ValueError, KeyError, TypeError, csv.Error, OverflowError, RecursionError) as exc:
        print(f'Invalid benchmark data: {exc}', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
