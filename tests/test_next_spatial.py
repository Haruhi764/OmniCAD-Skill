"""Compare the broad phase with an independently enumerated oracle."""
from itertools import combinations
import math
import random
import subprocess
import sys
import unittest
from unittest.mock import patch

from saturncad import primitives, spatial
from saturncad.manifest import InvalidJob


class CandidateTests(unittest.TestCase):
    def test_bounds_against_all_pairs(self):
        rng = random.Random(4387)
        for origin, scale in [(0,.0003), (1e7,100.), (-1e8, .25)]:
            for vertical in [True,False]:
                boxes=[]
                for n in range(260):
                    x = 0 if n < 180 else rng.randint(-50,50)
                    y = rng.randint(-50,50)
                    dx,dy = (rng.randint(0,12) for _ in range(2))
                    xy=(x,y,x+dx,y+dy) if vertical else (y,x,y+dy,x+dx)
                    boxes.append(tuple(origin+v*scale for v in xy))
                for gap in (0, scale/2, 2.1*scale):
                    expected={(i,j) for i,j in combinations(range(len(boxes)),2)
                              if all(max(boxes[i][k],boxes[j][k])-min(boxes[i][k+2],boxes[j][k+2])
                                     <= gap for k in (0,1))}
                    pairs = list(spatial.candidate_pairs(boxes, gap))
                    self.assertEqual(len(pairs),len(expected))
                    self.assertEqual({tuple(sorted(pair)) for pair in pairs},expected)
                    tree=spatial.BoxIndex(boxes)
                    self.assertEqual({(i,j) for i,b in enumerate(boxes) for j in tree.query(b,gap)
                                      if i<j},expected)

    def test_sparse_closed_paths_avoid_all_pairs(self):
        from saturncad import regions
        n=2000
        vertices=[[100*math.cos(math.tau*i/n),100*math.sin(math.tau*i/n)] for i in range(n)]
        candidate_pairs=regions.candidate_pairs
        visited=[]
        def metered(*args):
            for pair in candidate_pairs(*args):
                visited.append(pair)
                yield pair
        with patch.object(regions,"candidate_pairs",metered):
            primitives.validate(dict(id="H",type="pattern_hatch",pattern="SOLID",rings=[vertices]),.001)
        self.assertGreaterEqual(len(visited),n)
        self.assertLess(len(visited),4*n)

    def test_legacy_geometry_entrypoints(self):
        from saturncad import draft_audit
        from ezdxf.math import Vec2
        ring=primitives.hatch_polygon([(0,0,1),(2,0,0),(1,2,0)],.005)
        self.assertGreater(len(ring),3)
        self.assertTrue(primitives.intersect([(0,0),(5,0)],[(2,-1),(2,1)],.01))
        self.assertFalse(primitives.intersect([(0,0),(5,0)],[(2,.02),(2,.02)],.01))
        self.assertTrue(draft_audit.point_on_line(Vec2(1,.01),Vec2(0,0),Vec2(5,0),.01))

    def test_concave_notch_and_non_neighbour_contacts(self):
        outline = [[0,0],[10,0],[10,10],[6,10],[6,3],[4,3],[4,10],[0,10]]
        for rings in ([outline, [[2,5],[8,5],[8,6],[2,6]]],
                      [outline, [[1,3],[4,4],[1,5]]],
                      [[[0,0],[8,9],[1,8],[9,0],[6,-5]]],
                      [outline, [[1,1],[3,1],[3,5],[1,5]], [[2,3],[3.9,2],[2,5]]]):
            with self.subTest(rings=rings), self.assertRaises(InvalidJob):
                primitives.validate(dict(id="H",type="pattern_hatch",pattern="SOLID",rings=rings),.001)

    def test_help_and_intent_do_not_load_cad(self):
        code = """from saturncad import cli, intent
import sys
cli.parser().format_help()
intent.analyze("revise drawing")
assert 'ezdxf' not in sys.modules
"""
        subprocess.run([sys.executable, "-B", "-c", code],check=True)
