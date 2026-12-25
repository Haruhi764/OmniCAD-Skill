"""A-02. Two near-vertical arrow insertions can reverse their float sort order."""
from types import SimpleNamespace as NS
import unittest

from scripts import independent_readback as ir


class DimensionTips(unittest.TestCase):
    def check(self, points):
        # Coordinates from the regenerated south 8100 mm dimension.
        dim = ir.Record([(0, "DIMENSION"), (2, "*D3"), (3, "Standard"), (70, "32"),
                         (10, "4650"), (20, "22000.00000000001"), (50, "90"),
                         (13, "7400"), (23, "13900"), (14, "7400"), (24, "22000")])
        arrows = [ir.Record([(0,"INSERT"), (2, "TICK"), (10,str(x)), (20,str(y))]) for x,y in points]
        doc = NS(unit=1, dimstyles={"standard":ir.Record([])}, blocks={"*D3":arrows,"TICK":[1]})
        return "cache_tips" not in ir.dimension(doc, dim, [])["alerts"]

    def test_real_vertical_projection_is_invariant_to_insert_order(self):
        a = 4650.000000000002, 13900.00000000001
        b = 4650., 22000.00000000001
        for pair in ((a,b), (b,a)):
            self.assertTrue(self.check(pair))

    def test_no_duplicate_missing_extra_or_shifted_tip_allowed(self):
        a, b = (4650.,13900.), (4650.,22000.)
        for pair in ([a], [a,a], [b,b], [a,b,a], [a,(4650.+ir.EPS*1.01,22000.)],
                     [(4650.,13900.+ir.EPS*1.01),b]):
            with self.subTest(pair=pair):
                self.assertFalse(self.check(pair))
