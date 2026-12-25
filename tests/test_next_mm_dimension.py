"""An imported vertical dimension can have stale text-dependent extents.
Models a stale cache and a false positive separately, not a native replay.
"""
from types import SimpleNamespace as NS
import sys
import unittest
from unittest.mock import Mock, patch

from saturncad import backend


class LinearProbe:
    Handle,Layer,ObjectName="D2","DIM","AcDbRotatedDimension"
    Measurement=3600.
    def __init__(self, *, stale=False, text_drift=0., measurement_drift=0.):
        self.position=0.
        self.refreshed=not stale
        self.text_drift=text_drift
        self.measurement_drift=measurement_drift
        self.moves=[]

    def Update(self):
        self.refreshed=True

    @property
    def TextPosition(self):
        return (5990.+self.position,15700.+self.text_drift,0.)

    def GetBoundingBox(self):
        return ((5800.+self.position+(4.5 if not self.refreshed else 0.),13820.,0.),
                (7400.+self.position,17580.,0.))

    def Move(self,a,b):
        self.position+=b[0]-a[0]
        self.refreshed=True
        self.moves.append(self.position)
        if len(self.moves)==2:
            self.Measurement+=self.measurement_drift
            self.text_drift=0.


class NativeDimensionBoundary(unittest.TestCase):
    def sample(self, obj):
        variants={"pythoncom":NS(VT_ARRAY=1,VT_DISPATCH=2,VT_R8=4),
                  "win32com.client":NS(VARIANT=lambda _,v:v)}
        model=NS(Count=1,Item=lambda index:obj)
        doc=NS(SelectionSets=Mock(),ModelSpace=model)
        doc.SelectionSets.Add.return_value=Mock(Count=1)
        with patch.dict(sys.modules,variants):
            return backend.edit_samples(doc,unit_mm=1.)

    def test_millimetre_cache_normalized_before_first_observation(self):
        obj=LinearProbe(stale=True)
        self.assertEqual(self.sample(obj),{"AcDbRotatedDimension":"D2"})
        self.assertEqual(obj.moves,[.5,0.])

    def test_millimetre_measurement_drift_cannot_hide_behind_x(self):
        obj=LinearProbe(measurement_drift=.01)
        with self.assertRaisesRegex(RuntimeError,"measurement"):
            self.sample(obj)
        self.assertEqual(obj.moves,[.5,0.])

    def test_aligned_label_shift_cannot_hide_behind_x(self):
        obj=LinearProbe(text_drift=.2)
        obj.ObjectName="AcDbAlignedDimension"
        with self.assertRaisesRegex(RuntimeError,"restoration"):
            self.sample(obj)
        self.assertEqual(obj.moves,[.5,0.])

    def test_simple_entity_residual_vertical_drift_is_not_a_pass(self):
        class Distorted(LinearProbe):
            ObjectName="AcDbPolyline"
            def GetBoundingBox(self):
                lo,hi=super().GetBoundingBox()
                return lo,(hi[0],hi[1]+int(len(self.moves)==2),0.)
        obj=Distorted()
        with self.assertRaises(RuntimeError):
            self.sample(obj)
        self.assertEqual(obj.moves,[.5,0.])
