"""Adversarial regular geometry. No timing assertions on shared machines."""
from math import tau
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from saturncad.topology import inspect_topology, _Inspection
from saturncad.topology_entities import Budget, ellipse, spline
from saturncad.topology_geometry import Edge, signature


def strip(n):
    for i in range(n):
        yield complex(10000000+1000003*i, 50000000-i)


class StripTests(TestCase):
    def test_exact_center_index_has_spread_for_every_curve(self):
        def key_circle(c):
            return signature([Edge(c+3, c+3, c, 3., tau)], True)

        def key_ellipse(c):
            return ellipse(c, 3+0j, 0.6, 0, tau, 1, Budget(500), .02, full=True)[1]

        def key_spline(c):
            controls = [(c.real + k, c.imag + k**2) for k in range(3)]
            return spline(controls, (0.,0.,0.,1.,1.,1.), (), 2, 1, Budget(500), .02)[1]

        for make_key in (key_circle, key_ellipse, key_spline):
            with self.subTest(kind=make_key.__name__):
                keys = [make_key(c) for c in strip(128)]
                self.assertEqual(len(set(keys)), 128)
                self.assertGreater(len(set(map(hash, keys))), 120)

    def test_terminal_keys_keep_pairs_distinct(self):
        doc = ezdxf.new(units=4)
        for c in strip(256):
            doc.modelspace().add_line((c.real, c.imag), (c.real+5, c.imag))
        observed = []
        endpoints = _Inspection.endpoints

        def collect(self, plane, nodes):
            observed.append((len(nodes), len(set(map(hash, nodes)))))
            return endpoints(self, plane, nodes)

        with patch.object(_Inspection, 'endpoints', collect):
            report = inspect_topology(doc)
        self.assertEqual(report['by_code'].get('duplicate',0), 0)
        self.assertEqual(len(observed),1)
        self.assertEqual(observed[0][0],512)
        self.assertGreater(observed[0][1],500)

    def test_exact_duplicates_preserved_with_z_and_layer_separation(self):
        doc = ezdxf.new(units=4)
        doc.layers.add('OTHER')
        for c in strip(512):
            doc.modelspace().add_circle((c.real, c.imag), 300000)
        last = c.real, c.imag
        doc.modelspace().add_circle(last, 300000)
        doc.modelspace().add_circle(last, 300000, dxfattribs={'layer':'OTHER'})
        doc.modelspace().add_circle((*last, 1), 300000)
        doc.modelspace().add_circle(last, 300000.0001)
        self.assertEqual(inspect_topology(doc)['by_code'].get('duplicate'), 1)
