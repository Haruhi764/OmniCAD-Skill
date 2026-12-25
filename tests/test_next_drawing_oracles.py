"""Coordinate schedules transcribed separately from A-01 and I-01.

No detector thresholds, layer names, drawing IDs or hints from the encoder are
used to classify entities. A band is a full opening. The entrance sidelights
belong to the single double-door assembly and aren't separate wall bays.
"""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf

from saturncad import dxf
from saturncad.openings import infer_openings
from examples.engineering.architecture import offices
from examples.engineering.imperial import inspection_panel


def stations():
    schedule=Counter()
    for level,left in enumerate([4500,33450]):
        for x in (left+8550,left+11850):
            for y in (8050,15650,22750):
                schedule["door_opening",1,(x,y),(x,y+1050)]+=1
        for y in (7170,29730):
            for x in (900,4800,8700,12600,16500):
                if (level,x,y)==(0,8700,7170):
                    schedule["door_opening",2,(13700,7170),(15700,7170)]+=1
                else:
                    schedule["window_band",2,(left+x,y),(left+x+3000,y)]+=1
        for x in (left+120,left+20280):
            for y in (7850,11650,15450,19250,23050,26850):
                schedule["window_band",2,(x,y),(x,y+2200)]+=1
    return schedule


def recover(evidence):
    found=Counter()
    for item in evidence["features"]:
        kind=item["kind"]
        info=item["parameters"]
        if kind=="door_opening":
            ends=info["stations_mm"]
            count=info["leaf_count"]
        elif kind=="window_band":
            ends=[[sum(pair)/2 for pair in zip(*end["terminal_points_mm"])]
                  for end in info["boundaries"]]
            count=info["rail_count"]
        else:
            continue
        a,b=sorted(tuple(round(num,6) for num in xy) for xy in ends)
        found[kind,count,a,b]+=1
    return found


class Drawings(unittest.TestCase):
    def readback(self,job):
        with TemporaryDirectory() as root:
            path=Path(root)/"工程.dxf"
            dxf.save_new(dxf.build(job),path)
            return ezdxf.readfile(path)

    def test_geometry_only_double_storey_opening_inventory(self):
        doc=self.readback(offices())
        # Erase all metadata and keep several hundred distractors.
        for ent in list(doc.modelspace()):
            if ent.dxftype() in {"TEXT","MTEXT","DIMENSION"}:
                doc.modelspace().delete_entity(ent)
            else:
                ent.discard_xdata(dxf.APPID)
                ent.dxf.layer="0"
        observed=infer_openings(doc,tolerance_mm=.01)
        self.assertEqual(sum(stations().values()),56)
        self.assertEqual(recover(observed),stations())
        self.assertFalse(observed["summary"]["limits"])
        self.assertTrue(observed["requires_review"])
        # One door loses its swing. Do not infer that swing from other floors.
        arc=next(e for e in doc.modelspace().query("ARC") if e.dxf.radius==1050)
        doc.modelspace().delete_entity(arc)
        missing=stations()-recover(infer_openings(doc,tolerance_mm=.01))
        self.assertEqual(sum(missing.values()),1)
        self.assertEqual(next(iter(missing))[0],"door_opening")

    def test_inch_ports_and_paper_conversion(self):
        doc=self.readback(inspection_panel())
        self.assertEqual(doc.units,1)
        sheet=doc.layouts.active_layout()
        self.assertEqual(sheet.dxf.plot_paper_units,0)
        self.assertAlmostEqual(sheet.dxf.paper_width,17*25.4)
        self.assertAlmostEqual(sheet.dxf.paper_height,11*25.4)
        vp,=[v for v in sheet.query("VIEWPORT") if v.dxf.id!=1]
        self.assertAlmostEqual(vp.dxf.view_height/vp.dxf.height,12)
        model=doc.modelspace()
        centers=Counter(tuple(c.dxf.center)[:2] for c in model.query("CIRCLE"))
        self.assertEqual(centers,Counter((x,y) for x in range(33,148,6) for y in range(22,89,6)))
        self.assertEqual(len(model),354)
        self.assertEqual(sorted(round(d.get_measurement(),6) for d in model.query("DIMENSION")),[72,126])
        leaders=model.query("MULTILEADER")
        self.assertEqual(len(leaders),24)
        self.assertEqual(Counter(l.dxf.leader_type for l in leaders),{1:12,2:12})
        branches=[line for m in leaders for lead in m.context.leaders for line in lead.lines]
        self.assertEqual(len(branches),32)
        for line in branches:
            x,y,_=line.vertices[0]
            distance=min(((x-a)**2+(y-b)**2)**.5 for a,b in centers)
            self.assertLess(abs(distance-1.4)*25.4,.01)
