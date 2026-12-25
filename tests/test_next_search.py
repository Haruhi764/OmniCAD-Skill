"""Independent oracle for the planner's conflict and backjump machinery."""
from itertools import product
import random
import unittest

from ezdxf.math import Vec2

from saturncad.planning import Option, solve


def square(slot):
    return Option.make([slot],[],(Vec2(2*slot,0),Vec2(2*slot+1,1)))


class JointSearchProperties(unittest.TestCase):
    def test_exact_permutations(self):
        rng=random.Random(20950821)
        for _ in range(600):
            domains=[rng.sample(range(7),rng.randint(1,4)) for __ in range(rng.randint(2,7))]
            oracle=next((vals for vals in product(*domains) if len(set(vals))==len(vals)),None)
            plans,_,trace=solve([map(square,domain) for domain in domains],.01,budget=100_000)
            actual=tuple(p.value[0] for p in plans) if plans else None
            self.assertEqual(oracle,actual,(trace,domains))

    def test_tree_prefix_replacement_and_last_resort(self):
        domains=[[0,1]]+[[i] for i in range(2,67)]+[[0]]
        plans,_,trace=solve([map(square,d) for d in domains],.01,budget=300)
        self.assertEqual([p.value[0] for p in plans],[1]+list(range(2,67))+[0])
        self.assertEqual(trace["backjumps"],1)
        self.assertTrue(trace["complete"])

    def test_cutoff_is_not_infeasibility(self):
        plans,_,evidence=solve([[square(0)],[square(0),square(1)]],.01,budget=2)
        self.assertIsNone(plans)
        self.assertEqual(evidence["reason"],"search_budget")
        self.assertFalse(evidence["complete"])
