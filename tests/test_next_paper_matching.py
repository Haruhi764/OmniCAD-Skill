"""Differential tests for duplicate, reversed and high-degree CAD paths."""
from functools import lru_cache
from hashlib import sha256
import importlib.util
import math
from pathlib import Path
import random
from statistics import median
from time import perf_counter
from unittest import TestCase

from saturncad import reference_pdf as ref


IDENT = (1, 0, 0, 1, 0, 0)


def rc4():
    """Optional timing control from the local, unmodified 17278c7 export."""
    source = Path(".local/base-src/src/saturncad/reference_pdf.py")
    if not source.is_file():
        return None
    if sha256(source.read_bytes()).hexdigest() != "9adcaa8c23c53ded731c3741f5c2f2275ffb5a3c676fd90c29e36779adbda986":
        return None
    spec = importlib.util.spec_from_file_location("_rc4_paper", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(a, b, tolerance=.1):
    return ref.differences({"paths": a, "text": []}, {"paths": b, "text": []},
                           IDENT, tolerance)["geometry"]


def exhaustive(a, b, tolerance):
    """Independent bit-mask search. No spatial index, greedy ordering or grouping."""
    def eligible(item, other):
        kind, points = item
        label, pts = other
        return kind == label and any(all(math.dist(x, y) <= tolerance for x, y in zip(points, seq))
                                     for seq in (pts, pts[::-1]))
    edges = [[j for j, other in enumerate(b) if eligible(item, other)] for item in a]

    @lru_cache(None)
    def search(i, taken):
        if i == len(a):
            return 0
        best = search(i+1, taken)
        for j in edges[i]:
            if not taken & (1 << j):
                best = max(best, 1 + search(i+1, taken | (1 << j)))
        return best

    return search(0, 0)


class MatchTests(TestCase):
    def test_seeded_matching_against_exhaustive_oracle(self):
        rng = random.Random(410)
        for _ in range(300):
            def generate():
                result = []
                for _ in range(rng.randrange(1, 9)):
                    x = rng.randint(-3, 3) * .07
                    p = ((x, 0), (x, 10))
                    if rng.randrange(3) == 1:
                        p = (p[0], (x-.5, 3), (x+1, 7), p[1])
                    result.append(("curve" if len(p) == 4 else "line", rng.choice((p, p[::-1]))))
                return result

            a, b = generate(), generate()
            want = exhaustive(a, b, .1)
            for x, y in ((a, b), (b[::-1], a[::-1])):
                result = compare(x, y)
                self.assertEqual(result["matched"], want)
                self.assertEqual(len(result["matched_pairs"]), want)
                self.assertEqual(len(result["extra"]), len(y) - want)
                self.assertEqual(len(result["missing"]), len(x) - want)
                for pair in result["matched_pairs"]:
                    error = max(math.dist(u, v) for u, v in zip(pair["reference"], pair["generated"]))
                    self.assertLessEqual(error, .1)
                    self.assertAlmostEqual(pair["shift_pt"], error)

    def test_duplicate_capacity_remains_reassignable(self):
        source = {"paths": [], "text": [("A", (.09, 0))] * 8 + [("A", (0, 0))] * 7}
        target = {"paths": [], "text": [("A", (.09, 0))] * 9 + [("A", (.18, 0))] * 6}
        result = ref.differences(source, target, IDENT, .1)["text"]
        self.assertEqual(result["matched"], 15)
        self.assertEqual(result["missing"], [])

    def test_large_duplicate_sheet_preserves_counts_after_reassignment(self):
        def line(x):
            return "line", ((x, 0), (x, 20))
        a = [line(.09)]*10000 + [line(0)]*10000
        b = [line(.09)]*10000 + [line(.18)]*9997 + [line(.5)]*4
        start = perf_counter()
        result = compare(a, b)
        print(f"paper next mixed_duplicate n=20000 elapsed_s={perf_counter()-start:.6f}")
        self.assertEqual(result["matched"], 19997)
        self.assertEqual(len(result["missing"]), 3)
        self.assertEqual(result["extra"], [line(.5)]*4)

    def test_non_symmetric_controls_flip_with_curve_direction(self):
        first = ("curve", ((0, 0), (9, 2), (-5, 8), (.01, 20)))
        second = ("curve", ((-.01, 20), (-5, 8), (9, 2), (.01, 0)))
        wrong = ("curve", ((-.01, 20), (9, 2), (-5, 8), (.01, 0)))
        result = compare([first], [wrong, second], .03)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["extra"], [wrong])
        self.assertAlmostEqual(result["max_matched_shift_pt"], .02)

    def test_independent_affine_holdout_must_be_the_same_pair(self):
        base = [(0, 0), (10, 0), (0, 10)]
        with self.assertRaises(ValueError):
            ref.register(base + [(0, 0), (0, .00002)], base + [(0, .00002), (0, 0)], .001, "affine")
        m, residual = ref.register(base+[(5, 4)], [(1, 2), (21, 2), (11, 32), (15, 14)], .01, "affine")
        self.assertEqual((m, residual), ((2., 0., 1., 3., 1., 2.), 0.))

    def test_deterministic_paper_workloads(self):
        # Report wall time for comparison on the same host. No flaky timing threshold.
        n = 420
        baseline = rc4()
        for kind in ("duplicate", "fan", "common_ends", "grid"):
            def row(i, dx):
                if kind == "duplicate":
                    return "line", ((5+dx, 1), (10, 2))
                if kind == "fan":
                    return "line", ((0, 0), (i+1, 200+dx))
                if kind == "common_ends":
                    return "curve", ((0, 0), (2, i+dx), (3, i+1), (8, 8))
                return "line", ((i, i+dx), (i+10, i+dx))
            count = n if kind != "grid" else n*10
            a = [row(i, 0) for i in range(count)]
            b = [row(i, .01) for i in range(count-1)][::-1]
            for name, module in (("rc4", baseline), ("next", ref)):
                if module is None:
                    continue
                elapsed = []
                for _ in range(3):
                    start = perf_counter()
                    result = module.differences({"paths": a, "text": []}, {"paths": b, "text": []},
                                                IDENT, .1)["geometry"]
                    elapsed.append(perf_counter() - start)
                    self.assertEqual(result["matched"], count-1)
                    self.assertEqual(len(result["missing"]), 1)
                    self.assertFalse(result["extra"])
                print(f"paper {name} {kind} n={count} median_s={median(elapsed):.6f}")
