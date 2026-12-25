"""A-02 regression at the publish boundary. Real serialized DXF, simulated COM only."""
from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import ezdxf

from saturncad import backend, dxf, records
from test_next_dim_reflow import work
from test_next_mm_dimension import LinearProbe


class Imported(LinearProbe):
    TextOverride = "<>"
    LinearScaleFactor = 1.

    def __init__(self, *, on_first_refresh=None):
        super().__init__(stale=True)
        self.on_first_refresh = on_first_refresh
        self.events = []
        self.raw = 3600.

    @property
    def Measurement(self):
        if not self.refreshed:
            raise RuntimeError("eNotOpenForWrite: stale imported measurement")
        self.events.append("measure")
        return self.raw

    @Measurement.setter
    def Measurement(self, value):
        self.raw = value

    def Update(self):
        if not self.refreshed and self.on_first_refresh:
            self.on_first_refresh(self)
        self.events.append("update")
        super().Update()

    def Move(self, a, b):
        self.events.append("move")
        super().Move(a, b)


class QualificationRefresh(unittest.TestCase):
    def publish(self, obj, *, job=None, unit=1.):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name).resolve()
        seed = root / "标注.dxf"
        model = dxf.build(job or work())
        dxf.save_new(model, seed)
        obj.Handle = model.modelspace().query("DIMENSION")[0].dxf.handle
        self.pick = Mock(Count=1)
        doc = NS(ModelSpace=NS(Count=1, Item=lambda i: obj), SelectionSets=Mock())
        doc.SelectionSets.Add.return_value = self.pick
        host = Mock()
        host.open.return_value = host.bind.return_value = doc
        modules = {"pythoncom": NS(VT_ARRAY=1, VT_DISPATCH=2, VT_R8=4),
                   "win32com.client": NS(VARIANT=lambda _, value: value)}
        with patch.dict(sys.modules, modules), \
                patch.object(backend, "connect", return_value=NS()), \
                patch.object(backend, "owned_documents", return_value=nullcontext(host)), \
                patch.object(backend, "session_identity", return_value=NS(report=lambda: {"simulated": True})):
            return backend.AutoCAD(unit_mm=unit).publish(seed, root / "副本", None, True,
                                                       expected_seed_sha256=records.digest(seed))

    def test_read_only_after_update_and_restore_once(self):
        e = Imported()
        report = self.publish(e)
        self.assertEqual(report["edit_samples"], {e.ObjectName: e.Handle})
        self.assertEqual(e.moves, [.5, 0.])
        self.assertEqual(e.events[0], "update")
        self.assertEqual(e.events.count("update"), 3)
        self.pick.Delete.assert_called_once()

    def test_refresh_displaces_label_before_move(self):
        e = Imported(on_first_refresh=lambda o: setattr(o, "position", -219.563581640326))
        with self.assertRaisesRegex(RuntimeError, "refresh"):
            self.publish(e)
        self.assertEqual(e.moves, [])
        self.pick.Delete.assert_called_once()

    def test_stable_but_wrong_native_measurement_cannot_certify_itself(self):
        e = Imported(on_first_refresh=lambda o: setattr(o, "raw", 3599.5))
        with self.assertRaisesRegex(RuntimeError, "measurement"):
            self.publish(e)
        self.assertEqual(e.moves, [])
        self.pick.Delete.assert_called_once()

    def test_refresh_freezes_number_before_first_sample(self):
        e = Imported(on_first_refresh=lambda o: setattr(o, "TextOverride", "3600"))
        with self.assertRaisesRegex(RuntimeError, "override"):
            self.publish(e)
        self.assertEqual(e.moves, [])

    def test_wrong_native_class_at_identical_anchor(self):
        e = Imported()
        e.ObjectName = "AcDbAlignedDimension"
        with self.assertRaisesRegex(RuntimeError, "class"):
            self.publish(e)
        self.assertEqual(e.moves, [])

    def test_empty_automatic_override_can_be_reported_as_placeholder(self):
        e = Imported()
        e.TextOverride = ""
        self.assertTrue(self.publish(e)["editable_reopened"])
        self.assertEqual(e.moves, [.5, 0.])

    def test_only_the_first_read_accepts_equivalent_automatic_forms(self):
        class Mutated(Imported):
            def Move(self, a, b):
                super().Move(a, b)
                self.TextOverride = ""
        e = Mutated()
        with self.assertRaisesRegex(RuntimeError, "override"):
            self.publish(e)
        self.assertEqual(e.moves, [.5, 0.])

    def test_measurement_read_failure_after_update_stops_before_move(self):
        class Unreadable(Imported):
            @property
            def Measurement(self):
                raise RuntimeError("measurement unavailable")
        e = Unreadable()
        with self.assertRaisesRegex(RuntimeError, "measurement unavailable"):
            self.publish(e)
        self.assertEqual(e.events, ["update"])
        self.assertEqual(e.moves, [])

    def test_reference_is_derived_from_witnesses_not_cache_or_display_multiplier(self):
        with TemporaryDirectory() as root:
            doc = ezdxf.new()
            for kind in (0, 1):
                dim = doc.modelspace().add_linear_dim(base=(10, -1), p1=(10, 2), p2=(7, 6),
                                                      angle=0, override={"dimlfac": 1000.})
                dim.dimension.dxf.dimtype = 32 | kind
                dim.render()
                dim.dimension.dxf.actual_measurement = 888.
            seed = Path(root) / "projected.dxf"
            doc.saveas(seed)
            reopened = ezdxf.readfile(seed).modelspace().query("DIMENSION")
            self.assertEqual([(x.dxf.actual_measurement, x.override().get("dimlfac"))
                              for x in reopened], [(888., 1000.)] * 2)
            refs = list(backend._seed_labels(seed, with_geometry=True).values())
            self.assertEqual([s.kind for s in refs], ["AcDbRotatedDimension", "AcDbAlignedDimension"])
            self.assertEqual([s.measurement for s in refs], [3., 5.])

    def test_suppressed_text_does_not_count_as_a_live_dimension(self):
        e = Imported()
        e.TextOverride = " "
        with self.assertRaisesRegex(RuntimeError, "override"):
            self.publish(e)
        self.assertEqual(e.moves, [])

    def test_different_object_on_sampled_dimension_handle_is_blocked(self):
        e = Imported()
        e.ObjectName = "AcDbRadialDimension"
        with self.assertRaisesRegex(RuntimeError, "class"):
            self.publish(e)
        self.assertEqual(e.moves, [])

    def test_native_measurement_uses_display_scale_not_paper_scale(self):
        # Reproduce a 0.2 metre model edge whose native reading is 200 mm.
        class Metres(Imported):
            LinearScaleFactor = 1000.
            @property
            def TextPosition(self):
                return (.1 + self.position, -.024, 0.)
        specimen = work(0)
        specimen.update(units="m", display_units="mm")
        specimen["sheet"].update(scale_denominator=1, view_center=[.1,.06])
        specimen["entities"][0].update(start=[0.,0.], end=[.2,0.], base=[0.,-.024], expected=.2)
        e = Metres()
        e.raw = 200.
        self.publish(e, job=specimen, unit=1000.)
        self.assertEqual(e.moves, [.0005, 0.])

    def test_smaller_factor_and_inverse_units(self):
        for unit, factor in (("cm", .1), ("m", .001), ("in", 1/25.4), ("ft", 1/304.8)):
            with self.subTest(unit=unit):
                e = Imported()
                e.LinearScaleFactor = factor
                e.raw = 3600. * factor
                self.publish(e, job=dict(work(), display_units=unit))
                self.assertEqual(e.moves, [.5, 0.])

    def test_same_reading_with_wrong_scale_cannot_pass(self):
        e = Imported()
        e.LinearScaleFactor = 1000.
        with self.assertRaisesRegex(RuntimeError, "scale"):
            self.publish(e)
        self.assertEqual(e.moves, [])

    def test_bad_scale_on_restoration_must_be_observable(self):
        class LostScale(Imported):
            def Move(self, a, b):
                super().Move(a,b)
                if len(self.moves)==2:
                    self.LinearScaleFactor = float("nan")
        e = LostScale()
        with self.assertRaisesRegex(RuntimeError, "scale"):
            self.publish(e)
        self.assertEqual(e.moves, [.5, 0.])

    def test_invalid_native_scale_is_not_a_unit_factor(self):
        for factor in (True, None, 0., -1., float("inf"), float("nan"), "1"):
            with self.subTest(factor=factor):
                e = Imported()
                e.LinearScaleFactor = factor
                with self.assertRaisesRegex(RuntimeError, "scale"):
                    self.publish(e)
                self.assertEqual(e.moves, [])

    def test_must_not_accept_both_scaled_and_unscaled_readings(self):
        e = Imported()
        e.LinearScaleFactor = .1
        with self.assertRaisesRegex(RuntimeError, "measurement"):
            self.publish(e, job=dict(work(),display_units="cm"))
        self.assertEqual(e.moves, [])

    def test_nonunit_multiplier_keeps_the_model_tolerance(self):
        e = Imported()
        e.LinearScaleFactor = .001
        e.raw = 3.6 + 2.e-8  # A 2e-5 mm error, above the edit probe limit.
        with self.assertRaisesRegex(RuntimeError, "measurement"):
            self.publish(e, job=dict(work(),display_units="m"))
        self.assertEqual(e.moves, [])

    def test_oblique_aligned_dimension_uses_full_witness_length(self):
        class Aligned(Imported):
            ObjectName = "AcDbAlignedDimension"
            LinearScaleFactor = .1

            @property
            def TextPosition(self):
                return (self.initial[0] + self.position, *self.initial[1:])
        job = work()
        job.update(display_units="cm")
        job["sheet"].update(scale_denominator=1, view_center=[25,25])
        dim = job["entities"][0]
        dim.pop("angle")
        dim.update(type="aligned_dimension", start=[0,0], end=[30,40], expected=50, base=[-10,20])
        e = Aligned()
        e.initial = tuple(dxf.build(job).modelspace().query("DIMENSION")[0].dxf.text_midpoint)
        e.raw = 5.
        self.publish(e,job=job)
        self.assertEqual(e.moves,[.5,0.])

    def test_legacy_inherited_factor_and_explicit_override_keep_separate_sources(self):
        doc = ezdxf.new()
        doc.dimstyles.get("Standard").dxf.dimlfac = 100.
        for y, extras in ((-10.,{}),(-30.,{}),(-50.,{"dimlfac": .1})):
            dim = doc.modelspace().add_linear_dim(base=(0,y),p1=(0,0),p2=(100,0),override=extras)
            dim.render()
        with TemporaryDirectory() as root:
            file = Path(root)/"old.dxf"
            doc.saveas(file)
            with patch.object(ezdxf, "readfile", wraps=ezdxf.readfile) as full:
                refs = backend._seed_labels(file, with_geometry=True)
                full.assert_called_once()
            self.assertEqual([s.factor for s in refs.values()], [100.,100.,.1])

    def test_explicit_seed_factors_do_not_trigger_a_second_full_drawing_load(self):
        with TemporaryDirectory() as root:
            file = Path(root)/"current.dxf"
            dxf.save_new(dxf.build(work()),file)
            with patch.object(ezdxf,"readfile",side_effect=AssertionError("redundant parse")):
                ref, = backend._seed_labels(file,with_geometry=True).values()
            self.assertEqual(ref.factor,1.)

    def test_duplicate_and_invalid_scale_is_not_selected_by_order(self):
        from ezdxf.lldxf.types import DXFTag
        def scale(*pairs):
            tags = [DXFTag(1000,"DSTYLE"), DXFTag(1002,"{")]
            tags.extend(DXFTag(*pair) for pair in pairs)
            tags.append(DXFTag(1002,"}"))
            return backend._explicit_linear_factor(NS(get_xdata_list=lambda *_: tags))
        self.assertIsNone(scale((1070,176),(1070,144)))
        self.assertEqual(scale((1070,176),(1070,144),(1070,144),(1040,.1)),.1)
        for bad in ([(1070,144)], [(1070,144),(1070,1)], [(1040,144),(1040,100.)],
                    [(1070,144),(1040,1.),(1070,144),(1040,1000.)]):
            with self.subTest(tags=bad), self.assertRaises(ValueError):
                scale(*bad)
