"""Analytic pairs where first-fit cannot place a valid drawing."""
from copy import deepcopy
import unittest

from saturncad import draft_layout, dxf, records
from test_v13 import job,linear,spec


def trap():
    work=job([linear("short",0,24,-7),linear("long",12,60,-7),
              spec("line","limit",start=[57,4],end=[64,4])])
    work["drafting"]["layout"]={"dimensions":["short","long"],"max_lanes":1}
    return work


class JointPlanning(unittest.TestCase):
    def test_backtracks_when_short_dimension_takes_only_safe_lane(self):
        work=trap()
        expected=deepcopy(work)
        expected["entities"][0]["base"]=[0,7]
        self.assertTrue(records.clean(dxf.audit(dxf.build(expected),expected)))
        planned,report=draft_layout.plan(work,dxf.build(work))
        self.assertFalse(report["unplaced"])
        self.assertEqual(planned,expected)
        self.assertTrue(records.clean(dxf.audit(dxf.build(planned),planned)))

    def test_no_anonymous_block_leak_into_input_document(self):
        work=trap()
        doc=dxf.build(work)
        old=set(doc.entitydb.keys()),tuple(b.name for b in doc.blocks)
        draft_layout.plan(work,doc)
        self.assertEqual(old,(set(doc.entitydb.keys()),tuple(b.name for b in doc.blocks)))

    def test_impossible_component_never_returns_unsafe_partial_edit(self):
        work=trap()
        work["entities"].append(spec("line","limit2",start=[-1,4],end=[1,4]))
        work["entities"][0]["base"]=[0,7]
        # Both have a bottom option but they intersect there.
        result,r=draft_layout.plan(work,dxf.build(work))
        self.assertTrue(r["unplaced"])
        self.assertEqual(result,work)
        self.assertFalse(r["changes"])
