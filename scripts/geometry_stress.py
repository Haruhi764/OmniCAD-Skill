"""One bounded, synthetic, disk-backed geometry inspection per CLI invocation."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import faulthandler
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time

MIB = 1024 ** 2
MEMORY = 720 * MIB
TOL = .01


@dataclass(frozen=True)
class Case:
    kind: str
    nx: int
    ny: int = 1
    guides: int = 0
    gap: float = 0
    cap: int | None = None

    @property
    def count(self):
        return self.nx * self.ny * (2 if self.kind == 'duplicate' else 1) + self.guides

    @property
    def step(self):
        return {'control': 1000004, 'skew': 1000003}.get(self.kind)

    @property
    def boundary(self):
        return not self.step and self.kind != 'duplicate'


CASES = {
    'grid-100': Case('grid', 10, 10),
    'grid-1000': Case('grid', 40, 25),
    'grid-10000': Case('grid', 125, 80),
    'grid-100k': Case('grid', 400, 250),
    'grid-150k': Case('grid', 500, 300),
    'grid-150k-full': Case('grid', 500, 300, cap=150000),
    **{f'{kind}-{n}': Case(kind, n) for kind in ('control', 'skew')
       for n in (100, 1000, 2000, 4000, 8000, 32000)},
    'split-narrow': Case('split', 40, 25, gap=26.375),
    'split-wide': Case('split', 40, 25, gap=26.5),
    'overlap': Case('overlap', 10, 10),
    'cut-99': Case('overlap', 10, 10, cap=99),
    **{f'nested-{n}': Case('nested', n) for n in (100, 1000, 1001)},
    **{f'guides-{n}': Case('grid', 40, 25, guides=n) for n in (256, 257)},
    'duplicates-1000': Case('duplicate', 40, 25),
    'duplicates-1001': Case('duplicate', 77, 13),
}


def generate(ezdxf, case, path):
    doc = ezdxf.new('R2010')
    doc.units = 0 if case.step else 4
    doc.layers.add('HOLE')
    if case.guides:
        doc.layers.add('AXIS')
    space = doc.modelspace()
    for i in range(case.count - case.guides):
        row, col = divmod(i % (case.nx * case.ny), case.nx)
        x, y, r = 48 + col * 12, 64 + row * 16, 3
        if case.step:
            x, y, r = 10000000 + i * case.step, 50000000 - i, 300000
        elif case.kind == 'nested':
            x, y, r = 450, 450, 20 + i / 4
        elif case.gap and col >= 20:
            x += case.gap - 12
        elif case.kind == 'overlap' and i == 1:
            x = 52
        space.add_circle((x, y), r, dxfattribs={'layer': 'HOLE'})
    for i in range(case.guides):
        space.add_circle((282, 256), 1200 + i, dxfattribs={'layer': 'AXIS'})
    with path.open('x', encoding='utf8', newline='\n') as stream:
        doc.write(stream)


def file_digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(262144), b''):
            h.update(chunk)
    return h.hexdigest()


def circle_tags(path):
    """Read only the ASCII fixtures we write, independently of the DXF library."""
    with path.open('rb') as f:
        pairs = ((int(k), v.strip()) for k, v in zip(f, f, strict=True))
        previous = None
        for tag in pairs:
            if previous == (0, b'SECTION') and tag == (2, b'ENTITIES'):
                break
            previous = tag
        item = {}
        for key, value in pairs:
            if key == 0:
                if item:
                    yield item
                if value == b'ENDSEC':
                    return
                if value != b'CIRCLE':
                    raise ValueError('entity type')
                item = {}
            elif key in (5, 8, 10, 20, 30, 40):
                item[key] = value
    raise ValueError('unterminated entities')


def verify_input(case, path):
    handles = []
    # DXF class order can vary across interpreters. Hash actual, ordered geometry
    # separately so the raw input stays untouched and its own digest stays useful.
    geometry = hashlib.sha256(struct.pack('>d', .00001 if case.step else 1.))
    for i, tags in enumerate(circle_tags(path)):
        layer, z = tags[8], float(tags[30])
        x, y, r = (float(tags[k]) for k in (10, 20, 40))
        if i >= case.count - case.guides:
            valid = layer == b'AXIS' and (x, y, r) == (282, 256, i + 200)
        else:
            if case.step:
                target = (10**7 + case.step*i, 5*10**7 - i, 300000)
            elif case.kind == 'nested':
                target = (450, 450, (80+i)/4)
            else:
                col, row = i % case.nx, (i // case.nx) % case.ny
                u = 12*(4+col)
                if case.gap and col >= 20:
                    u = 276 + case.gap + 12*(col-20)
                target = (52 if case.kind == 'overlap' and i == 1 else u, 16*(4+row), 3)
            valid = layer == b'HOLE' and (x, y, r) == target
        if not valid or z != 0:
            raise ValueError('circle geometry')
        geometry.update(layer + struct.pack('>4d', x, y, z, r))
        handles.append(tags[5].decode('ascii'))
    if len(handles) != case.count or len(set(handles)) != case.count:
        raise ValueError('entity count or identity')
    return handles, geometry.hexdigest()


def expected(case):
    """Geometric targets and budget contracts, never inferred from the actual report."""
    n, cap = case.count, case.cap or 100000
    done = min(n, cap)
    pairs = n*(n-1)//2 if case.kind == 'nested' else int(case.kind == 'overlap' and n <= cap)
    duplicates = n//2 if case.kind == 'duplicate' else 0
    codes, reasons, limits, blockers = {}, {}, [], []
    if n > cap:
        codes = reasons = {'max_entities': 1}
        limits = ['incomplete_topology', 'entity_budget']
    elif pairs > 500000:
        codes = reasons = {'max_candidates': 1}
        limits = ['incomplete_topology']
    elif duplicates:
        codes = {'duplicate': duplicates}
        if duplicates > 1000:
            reasons = {'max_findings': 1}
            limits = ['incomplete_topology']
    elif case.kind == 'overlap':
        codes, blockers = {'boundary_intersection': 2}, ['topology_error']
    elif case.guides > 256:
        limits = ['feature_budget']
    patterns = 2 if case.gap else int(case.kind == 'grid' or bool(case.step))
    semantics = None if n > cap else dict(
        model_entities=n, circles=n, pattern_circles=n-case.guides if patterns else 0,
        by_kind={'hole_array': patterns} if patterns else {}, ignored={},
        limits={'guide_probes': 1000} if case.guides > 256 else {})
    return dict(state='failed' if blockers else 'incomplete' if limits else 'review',
                limitations=limits, blockers=blockers, approval=False, model_entities=n,
                mm_per_unit=.00001 if case.step else 1., boundary_layers=['hole'] if case.boundary else [],
                max_entities=cap, visited=done, inspected=done, closed_paths=done, segments=done,
                candidate_pairs=min(pairs, 500000), by_code=codes, coverage_reasons=reasons,
                complete=not reasons, findings_stored=min(1000, sum(codes.values())),
                findings_dropped=max(0, duplicates-1000), semantics=semantics,
                datums_run=n <= cap, audit=None if n > cap else {'audit_errors': 0, 'audit_fixes': 0})


def observation(result):
    s, t, m = result['summary'], result['topology'], result['semantics']
    return dict(state=s['state'], limitations=s['limitations'], blockers=s['blockers'],
                approval=s['approval'], model_entities=s['model_entities'],
                mm_per_unit=s['units']['mm_per_unit'], boundary_layers=t['scope']['boundary_layers'],
                max_entities=t['limits']['max_entities'],
                **{k: t['counts'][k] for k in ('visited', 'inspected', 'closed_paths', 'segments',
                                                'candidate_pairs', 'findings_dropped')},
                by_code=t['by_code'], coverage_reasons=t['coverage']['reasons'],
                complete=t['complete'], findings_stored=len(t['findings']),
                semantics=None if m is None else {k: m['summary'][k] for k in
                    ('model_entities', 'circles', 'pattern_circles', 'by_kind', 'ignored', 'limits')},
                datums_run=result['datums'] is not None, audit=result['audit'])


def check_features(case, handles, result):
    """Compare actual handle sets and fitted geometry, independent of feature order."""
    if case.kind == 'overlap' and not case.cap:
        fs = result['topology']['findings']
        return len(fs) == 2 and all(
            {r['handle'] for r in f['refs']} == set(handles[:2]) and
            math.dist(f['at'], [50, 64+sign*math.sqrt(5), 0]) < 1e-7
            for f, sign in zip(sorted(fs, key=lambda f: f['at'][1]), (-1, 1)))
    if case.kind == 'duplicate':
        return all([r['handle'] for r in f['refs']] == [handles[i], handles[i+case.count//2]]
                   for i, f in enumerate(result['topology']['findings']))
    if not result['semantics']:
        return case.count > (case.cap or 100000)
    features = result['semantics']['features']
    if case.kind == 'nested':
        return not features
    if len(features) != (2 if case.gap else 1):
        return False
    for side, feature in enumerate(sorted(features, key=lambda f: f['parameters']['center_mm'])):
        p = feature['parameters']
        group = ([h for i, h in enumerate(handles) if i % 40 // 20 == side]
                 if case.gap else handles[:case.nx * case.ny])
        nx, ny = (20 if case.gap else case.nx), case.ny
        dx, dy, angle = 12., 16., 0.
        center = [48+6*(nx-1)+side*(228+case.gap), 64+8*(ny-1)]
        if case.step:
            step = case.step * .00001
            center = [100+(nx-1)*step/2, 500-(nx-1)*.000005]
            dx, dy, angle = math.hypot(step, .00001), 0., math.degrees(math.atan2(-.00001, step))
        if abs(math.remainder(p['direction_deg']-angle, 180)) > 45:
            nx, ny, dx, dy, angle = ny, nx, dy, dx, angle+90
        if not (feature['kind'] == 'hole_array' and sorted(feature['members']) == sorted(group)
                and p['count'] == len(group) and p['shape'] == [nx, ny]
                and math.dist(p['pitch_mm'], [dx, dy]) < 1e-7
                and abs(math.remainder(p['direction_deg']-angle, 180)) < 1e-7
                and math.dist(p['center_mm'], center) < 1e-7 and abs(p['radius_mm']-3) < 1e-7
                and 0 <= p['max_error_mm'] <= TOL):
            return False
    return True


def memory_limit():
    """CLI process only. Never set global limits or start another process."""
    if sys.platform == 'win32':
        import ctypes as c
        size, dw = c.c_size_t, c.c_uint32

        class Job(c.Structure):
            _fields_ = [('times', c.c_uint64*2), ('flags', dw), ('ws', size*2),
                        ('active', dw), ('affinity', size), ('priority', dw*2),
                        ('io', c.c_uint64*6), ('process', size), ('other', size*3)]

        k = c.windll.kernel32
        k.CreateJobObjectW.restype = c.c_void_p
        job = c.c_void_p(k.CreateJobObjectW(None, None))
        info = Job(flags=0x108, active=1, process=MEMORY)
        if not (job and k.SetInformationJobObject(job, 9, c.byref(info), c.sizeof(info))
                and k.AssignProcessToJobObject(job, c.c_void_p(-1))):
            raise c.WinError()
        return 'windows_process_commit'
    if sys.platform.startswith('linux'):
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        bound = MEMORY if soft == resource.RLIM_INFINITY else min(soft, MEMORY)
        resource.setrlimit(resource.RLIMIT_AS, (bound, hard))
        return 'linux_address_space'
    return 'peak_rss_watch'


def peak_bytes():
    if sys.platform == 'win32':
        import ctypes as c
        # PROCESS_MEMORY_COUNTERS: two DWORDs, then eight SIZE_T values.
        buf = (c.c_uint32 * (2 + 2*c.sizeof(c.c_size_t)))()
        buf[0] = c.sizeof(buf)
        if not c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(buf), buf[0]):
            raise c.WinError()
        return c.c_size_t.from_buffer(buf, 8).value
    import resource
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == 'darwin' else rss*1024


@contextmanager
def isolated(directory):
    """Keep the dependency's disposable settings and empty font cache within this run."""
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        cache = Path(temp) / 'ezdxf'
        cache.mkdir()
        (cache/'font_manager_cache.json').write_text('{"version":2,"font-faces":[]}', encoding='ascii')
        (cache/'ezdxf.ini').write_text('[core]\nwrite_fixed_meta_data_for_testing=true\n', encoding='ascii')
        env = dict(XDG_CONFIG_HOME=temp, XDG_CACHE_HOME=temp, HOME=temp, USERPROFILE=temp,
                   EZDXF_CONFIG_FILE='', OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
        old = {key: os.environ.get(key) for key in env}
        cwd = Path.cwd()
        try:
            os.environ.update(env)
            os.chdir(temp)
            yield
        finally:
            os.chdir(cwd)
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def save(path, data):
    with path.open('x', encoding='utf8', newline='\n') as file:
        remaining = 24*MIB
        for piece in json.JSONEncoder(allow_nan=False, separators=(',', ':')).iterencode(data):
            remaining -= len(piece)  # ensure_ascii, one byte per character
            if remaining < 0:
                raise OverflowError('report size limit')
            file.write(piece)
        file.write('\n')


class Run:
    def __init__(self, directory, name, seconds, events):
        self.start = time.perf_counter()
        self.directory, self.events = directory, events
        self.active, self.times = {}, {}
        self.case = case = CASES[name]
        self.data = dict(schema='geometry-stress.v1', case=name, python=sys.version.split()[0],
                         platform=sys.platform, timeout_s=seconds, memory_limit_bytes=MEMORY,
                         tolerance_mm=TOL, design=dict(nx=case.nx, ny=case.ny, gap_mm=case.gap,
                         guides=case.guides, x_step_ticks=case.step), expected=expected(case))

    def event(self, action, stage, **fields):
        print(json.dumps(dict(event=action, stage=stage, elapsed_s=round(time.perf_counter()-self.start, 6),
                              **fields)),
              file=self.events, flush=True)

    def enter(self, stage):
        self.active[stage] = time.perf_counter()
        self.event('enter', stage)

    def leave(self, stage):
        self.times[stage] = round(self.times.get(stage, 0)+time.perf_counter()-self.active.pop(stage), 6)
        self.event('leave', stage)

    def finish(self, status, code, **evidence):
        now = time.perf_counter()
        partial = {k: round(now-t, 6) for k, t in self.active.copy().items()}
        data = dict(self.data, status=status, exit_code=code, elapsed_s=round(now-self.start, 6),
                    stages_s=self.times.copy(), unfinished_s=partial, peak_rss_bytes=peak_bytes(),
                    **evidence)
        save(self.directory/'result.json', data)
        summary = {k: data[k] for k in ('case', 'status', 'exit_code', 'elapsed_s',
                                       'peak_rss_bytes', 'mismatches', 'exception') if k in data}
        if 'actual' in data:
            actual = data['actual']
            summary.update(inspection_state=actual['state'], model_entities=actual['model_entities'],
                           inspected=actual['inspected'], candidate_pairs=actual['candidate_pairs'],
                           pattern_circles=(actual['semantics'] or {}).get('pattern_circles'),
                           limitations=actual['limitations'])
        print(json.dumps(summary), flush=True)
        return code


@contextmanager
def measure(run, targets):
    """Time the actual public calls. No replacement of application functions."""
    names = {fn.__code__: label for label, fn in targets.items()}
    mon = getattr(sys, 'monitoring', None)
    if mon is None:
        def profile(frame, event, arg):
            if event in ('call', 'return') and (stage := names.get(frame.f_code)):
                (run.enter if event == 'call' else run.leave)(stage)
        previous = sys.getprofile()
        run.data['timer'] = 'setprofile'
        sys.setprofile(profile)
        try:
            yield
        finally:
            sys.setprofile(previous)
    else:
        run.data['timer'] = 'monitoring'
        key = mon.PROFILER_ID
        mon.use_tool_id(key, 'geometry_stress')
        start, end = mon.events.PY_START, mon.events.PY_RETURN
        try:
            mon.register_callback(key, start, lambda code, offset: run.enter(names[code]))
            mon.register_callback(key, end, lambda code, offset, value: run.leave(names[code]))
            for code in names:
                mon.set_local_events(key, code, start | end)
            yield
        finally:
            for code in names:
                mon.set_local_events(key, code, 0)
            for event in (start, end):
                mon.register_callback(key, event, None)
            mon.free_tool_id(key)


def benchmark(run):
    case = run.case
    path = run.directory/'input.dxf'
    run.enter('load')
    import ezdxf
    from saturncad import datum, inspection, semantics, topology
    run.data['ezdxf'] = ezdxf.__version__
    run.leave('load')
    run.enter('generate')
    generate(ezdxf, case, path)
    gc.collect()
    run.leave('generate')
    run.enter('verify_input')
    handles, geometry = verify_input(case, path)
    run.data.update(input_bytes=path.stat().st_size, sha256=file_digest(path), geometry_sha256=geometry)
    run.event('ready', 'input', sha256=run.data['sha256'], geometry_sha256=geometry, entities=len(handles))
    run.leave('verify_input')
    targets = dict(read=ezdxf.readfile, topology=topology.inspect_topology,
                   semantics=semantics.infer_features, datums=datum.inspect_datums,
                   audit=ezdxf.document.Drawing.audit)
    options = {'max_entities': case.cap} if case.cap else {}
    with measure(run, targets):
        run.enter('inspect')
        result = inspection.inspect_drawing(path, tolerance_mm=TOL,
                  boundary_layers=['HOLE'] if case.boundary else [],
                  mm_per_unit=.00001 if case.step else None, **options)
        run.leave('inspect')
    run.enter('save_inspection')
    save(run.directory/'inspection.json', result)
    run.leave('save_inspection')
    run.enter('compare')
    actual = run.data['actual'] = observation(result)
    issues = run.data['mismatches'] = [k for k, v in run.data['expected'].items() if v != actual[k]]
    if not (result['summary']['sha256'] == run.data['sha256'] == file_digest(path)):
        issues.append('sha256')
    if not check_features(case, handles, result):
        issues.append('geometric_evidence')
    compact = result['summary']
    if any(compact['topology'].get(k) != result['topology'][k]
           for k in ('status','counts','complete','by_code','coverage')):
        issues.append('topology_summary')
    if actual['semantics'] is None:
        if 'skipped' not in compact['features'] or 'skipped' not in compact['datums']:
            issues.append('skipped_summary')
    else:
        features = compact['features']
        patterns = actual['semantics']['by_kind'].get('hole_array', 0)
        if (features.get('functional_roles_verified') is not False or
                features.get('geometric_patterns') != ({'circle_array': patterns} if patterns else {}) or
                any(features.get(k) != v for k, v in actual['semantics'].items() if k != 'by_kind')):
            issues.append('feature_summary')
    if (not {'read', 'topology'} <= run.times.keys() or
            any((key in run.times) != (result[key] is not None) for key in ('semantics','datums','audit'))):
        issues.append('execution_coverage')
    run.leave('compare')
    return ('mismatch', 1) if issues else ('match', 0)


def location(frame):
    # Avoid absolute source paths, locals, argv and arbitrary exception text.
    stack = []
    while frame and len(stack) < 8:
        stack.append([frame.f_code.co_name, frame.f_lineno])
        frame = frame.f_back
    return stack


def supervise(run, done):
    while not done.wait(.05):
        if time.perf_counter()-run.start >= run.data['timeout_s']:
            status, code = 'timeout', 124
        elif peak_bytes() >= MEMORY:
            status, code = 'memory_limit', 125
        else:
            continue
        try:
            run.finish(status, code, stack=location(sys._current_frames().get(threading.main_thread().ident)))
        finally:
            os._exit(code)


def execute(run):
    done = threading.Event()
    timer = threading.Thread(target=supervise, args=(run, done), daemon=True)
    evidence = {}
    try:
        run.data['memory_guard'] = memory_limit()
        run.event('start', 'benchmark', **run.data)
        timer.start()
        with isolated(run.directory):
            status, code = benchmark(run)
    except BaseException as error:
        trace = error.__traceback__
        while trace.tb_next:
            trace = trace.tb_next
        status, code = ('memory_limit', 125) if isinstance(error, MemoryError) else ('error', 3)
        evidence = dict(exception=type(error).__name__, errno=getattr(error, 'errno', None),
                        stack=location(trace.tb_frame))
        del trace
    finally:
        done.set()
        if timer.is_alive():
            timer.join()
    if code == 125:
        gc.collect()
    elif time.perf_counter()-run.start >= run.data['timeout_s']:
        status, code = 'timeout', 124
    elif peak_bytes() >= MEMORY:
        status, code = 'memory_limit', 125
    return run.finish(status, code, **evidence)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'Invalid arguments. See geometry_stress.py --help.\n')


def main(argv=None):
    parser = Parser(prog='geometry_stress.py', description=__doc__, allow_abbrev=False)
    parser.add_argument('case', choices=CASES)
    parser.add_argument('output', type=Path, help='new directory inside an existing parent')
    parser.add_argument('--timeout', type=int, default=60, help='whole run in seconds (1..120)')
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 120:
        parser.error('timeout')
    if str(args.output).startswith(('\\\\', '//')):
        parser.error('local output required')
    try:
        directory = args.output.absolute()
        directory.mkdir(exist_ok=False)
    except (OSError, ValueError):
        print('A new output directory with a writable existing parent is required.', file=sys.stderr)
        return 2
    try:
        with (directory/'events.jsonl').open('x', encoding='utf8') as events, open(os.devnull, 'w') as sink:
            # C-level backstop if a native operation prevents the Python watchdog from running.
            faulthandler.dump_traceback_later(args.timeout+3, file=sink, exit=True)
            try:
                return execute(Run(directory, args.case, args.timeout, events))
            finally:
                faulthandler.cancel_dump_traceback_later()
    except (OSError, ValueError, RuntimeError):
        print('Evidence write or guard failure. Retain the partial run.', file=sys.stderr)
        return 3


if __name__ == '__main__':
    source = Path(__file__).resolve().parents[1]/'src'
    if (source/'saturncad/inspection.py').is_file():
        sys.path.insert(0, str(source))
    raise SystemExit(main())
