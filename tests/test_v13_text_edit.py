import unittest
from unittest.mock import Mock
from saturncad import backend

class TextEditEvidence(unittest.TestCase):
    def fixture(self, ignore_move=False):
        from test_v121 import EditProxyTests
        harness=EditProxyTests()
        doc,e,pick=harness.fixture(1)
        e.ObjectName="AcDbText"
        e.Handle="380"
        e.Layer="0"
        e.Alignment=0
        e.TextString="211.250"
        e.InsertionPoint=(10.,20.,0.)
        e.GetBoundingBox=Mock(side_effect=RuntimeError("Invalid extents"))
        def move(a,b):
            if not ignore_move:
                e.InsertionPoint=(e.InsertionPoint[0]+b[0]-a[0],20.,0.)
        e.Move=Mock(side_effect=move)
        return harness,doc,e

    def test_unmeasurable_text_uses_original_anchor_and_restores(self):
        harness,doc,e=self.fixture()
        with harness.variants(), self.assertLogs("saturncad.backend",level="INFO") as evidence:
            result=backend.edit_samples(doc)
        self.assertIn("index=0 kind=AcDbText handle=380 layer=0",str(evidence.output))
        self.assertEqual(result,{"AcDbText":"380"})
        self.assertEqual(e.InsertionPoint,(10,20,0))
        self.assertEqual(e.Move.call_count,2)
        e.GetBoundingBox.assert_not_called()

    def test_unmoved_text_is_never_verified(self):
        harness,doc,e=self.fixture(ignore_move=True)
        with harness.variants(), self.assertRaisesRegex(RuntimeError,"translation"):
            backend.edit_samples(doc)
        self.assertEqual(e.Move.call_count,2)

