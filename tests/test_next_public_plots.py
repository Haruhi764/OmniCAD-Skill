"""Portable checks plus read-only integration on the six authorized originals."""
from collections import Counter
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import SkipTest, TestCase, mock

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject as N,
                           NumberObject, TextStringObject as T)

# Bind to this source tree even if a different "scripts" package is importable.
_spec = spec_from_file_location("prepare_plots", Path(__file__).absolute().parents[1] /
                                "scripts" / "prepare_plots.py")
plots = module_from_spec(_spec)
_spec.loader.exec_module(plots)


IDS = {"A-01", "I-01", "M-01", "M-03", "C-01", "S-01"}


def digest(data):
    return sha256(data).hexdigest()


def render_72(data, dims):
    # Independent third resolution. Hash the entire unscaled RGB plane.
    run = subprocess.run([shutil.which("pdftoppm"), "-r", "72", "-f", "1", "-l", "1",
                          "-singlefile", "-"], input=data, capture_output=True, check=True,
                         timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    header = f"P6\n{dims[0]} {dims[1]}\n255\n".encode()
    if run.stderr or not run.stdout.startswith(header):
        raise AssertionError("Unexpected raster diagnostic or dimensions")
    plane = run.stdout[len(header):]
    if len(plane) != dims[0]*dims[1]*3:
        raise AssertionError("Incomplete raster")
    return digest(plane)


def font_bytes(page):
    font = page["/Resources"]["/Font"]["/F1"]
    child = font["/DescendantFonts"][0].get_object()
    return (font["/BaseFont"], font["/ToUnicode"].get_data(), child["/W"],
            child["/FontDescriptor"]["/FontFile2"].get_data())


def layer_names(reader):
    oc = reader.root_object["/OCProperties"]
    return ([str(o.get_object()["/Name"]) for o in oc["/OCGs"]],
            [str(o.get_object()["/Name"]) for o in oc["/D"]["/Order"]])


def encode(writer):
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


@contextmanager
def workspace():
    # No fresh checkout needs to create an evidence tree. In the development
    # copy, keep the scratch directory under the assigned evidence folder.
    parent = plots.BASE if plots._plain(plots.BASE, directory=True, optional=True) else Path(".")
    with TemporaryDirectory(prefix=".test-plots-", dir=parent) as scratch:
        yield Path(scratch).absolute().relative_to(Path.cwd())


def native_inputs():
    # Incomplete, malformed or changed inputs must fail before detecting tools.
    sources = plots._inputs(allow_absent=True)
    if not sources:
        raise SkipTest("all six private original PDFs are absent")
    return sources


class _GeneralChecks:
    def test_untrusted_bytes_never_reach_parser_or_renderer(self):
        with mock.patch.object(plots.pypdf, "PdfReader", side_effect=AssertionError), \
                mock.patch.object(plots.subprocess, "run", side_effect=AssertionError):
            for bad in (b"", b"%PDF-1.7\n%%EOF", self.raw + b"\n", self.raw[:-1],
                        self.raw.replace(b"/Title", b"/Other", 1), self.originals["M-01"],
                        b"x"*(plots.MAX_BYTES+1)):
                with self.assertRaisesRegex(plots.Refused, "untrusted_source"):
                    plots.prepare_plot("A-01", bad)
            for unsafe in ("../A-01", "A-01.pdf", "A-01 ", "I-01:bad", "A-01\u202e",
                           "a-01", "M-01V", "CON", r"dir\C-01", "A-01\x00"):
                with self.assertRaisesRegex(plots.Refused, "unknown_sheet"):
                    plots.prepare_plot(unsafe, self.raw)

    def test_short_or_diagnostic_raster_is_not_a_comparison(self):
        for code, stderr, raw in ((1, b"", b""), (0, b"error", b""),
                                  (0, b"", b"P6\n3 3\n255\n"+b"\0"*26),
                                  (0, b"", b"P6\n9 1\n255\n"+b"\0"*27)):
            result = subprocess.CompletedProcess(["pdftoppm"], code, raw, stderr)
            with mock.patch.object(plots.shutil, "which", return_value="pdftoppm"), \
                    mock.patch.object(plots.subprocess, "run", return_value=result):
                with self.assertRaises(plots.Refused):
                    plots._full_page(self.raw, (1, 1))

    def test_filenames_and_existing_evidence_are_protected(self):
        files = self.disposable_copies()
        with workspace() as temp:
            dest, audit = temp/"samples", temp/"checks.json"
            with mock.patch.multiple(plots, BASE=temp, SAMPLES=dest, AUDIT=audit):
                bad = files.copy()
                bad["../other.pdf"] = bad.pop("A-01.pdf")
                with self.assertRaisesRegex(plots.Refused, "unsafe_sample_names"):
                    plots._publish(bad, {}, False)
                self.assertFalse(dest.exists())
                with self.assertRaisesRegex(plots.Refused, "incomplete_sample_set"):
                    plots._publish(files, {}, True)
                self.assertFalse(dest.exists())
                plots._publish(files, {}, False)
                plots._publish(files, {}, True)
                self.assertEqual(set(p.name for p in dest.iterdir()), set(files))
                before = {p.name: p.stat().st_mtime_ns for p in dest.iterdir()}
                plots._publish(files, {}, False)
                self.assertEqual(before, {p.name: p.stat().st_mtime_ns for p in dest.iterdir()})
                with self.assertRaisesRegex(plots.Refused, "audit_mismatch"):
                    plots._publish(files, {"different": True}, False)
                different = files | {"A-01.pdf": files["M-01.pdf"]}
                with self.assertRaisesRegex(plots.Refused, "copy_not_identical"):
                    plots._publish(different, {}, False)
                self.assertEqual((dest/"A-01.pdf").read_bytes(), files["A-01.pdf"])
                (dest/"unexpected.txt").write_text("synthetic", encoding="utf8")
                with self.assertRaisesRegex(plots.Refused, "unexpected_sample_set"):
                    plots._verify_files(files)

    def test_symlinks_or_parent_escapes_rejected_before_read(self):
        with self.assertRaises(plots.Refused):
            plots._plain(Path("../out.pdf"))
        with mock.patch.object(Path, "lstat") as info:
            info.return_value.st_file_attributes = 1024  # FILE_ATTRIBUTE_REPARSE_POINT
            with self.assertRaisesRegex(plots.Refused, "unsafe_file_type"):
                plots._read(Path("synthetic.pdf"))


def blank_document():
    writer = PdfWriter()
    writer.metadata = {}
    writer.add_blank_page(width=96, height=72)
    return writer


class Portable(_GeneralChecks, TestCase):
    """Synthetic controls are always untrusted. No data pins are overridden."""

    @classmethod
    def setUpClass(cls):
        cls.originals = {}
        for sheet in IDS:
            writer = blank_document()
            writer.metadata = {"/Title": "Synthetic test only - " + sheet}
            cls.originals[sheet] = encode(writer)
        cls.raw = cls.originals["A-01"]

    def disposable_copies(self):
        # Exercise only the file-handling primitive in a temporary directory.
        return {sheet+".pdf": data for sheet, data in self.originals.items()}

    def test_no_sources_is_skip_only_in_native_test_setup(self):
        with workspace() as temp, mock.patch.object(plots, "BASE", temp/"absent"/"evidence"/"plots"):
            with self.assertRaisesRegex(SkipTest, "all six"):
                native_inputs()
            for check in (False, True):
                with self.assertRaisesRegex(plots.Refused, "missing_sources"):
                    plots.prepare(check=check)
            self.assertFalse((temp/"absent").exists())

    def test_one_to_five_sources_and_complete_mismatch_fail_without_poppler(self):
        with workspace() as temp, mock.patch.object(plots, "BASE", temp/"plots"), \
                mock.patch.object(shutil, "which", return_value=None), \
                mock.patch.object(plots.pypdf, "PdfReader", side_effect=AssertionError):
            for n, (sheet, (token, _, _)) in enumerate(plots.SHEETS.items(), 1):
                path = temp/f"com-{token}-01"/"out"/"sheet.pdf"
                path.parent.mkdir(parents=True)
                path.write_bytes(self.originals[sheet])
                expected = "incomplete_sources" if n < 6 else "untrusted_source"
                with self.subTest(present=n):
                    with self.assertRaisesRegex(plots.Refused, expected):
                        native_inputs()
                    with self.assertRaisesRegex(plots.Refused, expected):
                        plots.prepare(check=True)

    def test_bad_node_and_oversize_are_not_absence(self):
        with workspace() as temp, mock.patch.object(plots, "BASE", temp/"plots"):
            (temp/"com-office-01").write_bytes(b"invalid node")
            with self.assertRaisesRegex(plots.Refused, "unsafe_file_type"):
                native_inputs()
            path = temp/"size.bin"
            path.write_bytes(b"x"*(plots.MAX_BYTES+1))
            with self.assertRaisesRegex(plots.Refused, "oversize_file"):
                plots._read(path)

    def test_no_poppler_does_not_simulate_a_successful_comparison(self):
        with mock.patch.object(shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError):
            with self.assertRaisesRegex(plots.Refused, "pdftoppm_missing"):
                plots._full_page(self.raw, (96, 72))

    def test_missing_visual_difference_or_ambiguous_attribution_fails(self):
        white = memoryview(b"\xff"*64)
        black = memoryview(b"\0"*64)
        windows = [("A", 0, 0, 1, 1), ("字", 1, 0, 2, 1)]
        for actual, boxes, expected in ((white, windows, "no_visible_glyph_difference"),
                                        (black, windows[:1]*2, "overlapping_glyph_windows")):
            with self.subTest(reason=expected), \
                    mock.patch.object(plots, "_rewrite", return_value=b"control"), \
                    mock.patch.object(plots, "_raster", side_effect=[actual, white]):
                with self.assertRaisesRegex(plots.Refused, expected):
                    plots._visibility(self.raw, None, "A-01", (2, 2), boxes)

    def test_opaque_default_layer_required_without_any_original(self):
        writer = blank_document()
        group = writer._add_object(DictionaryObject({N("/Type"): N("/OCG"), N("/Name"): T("INK")}))
        oc = {"/OCGs": [group], "/D": {"/Order": [group], "/OFF": []}}
        state = {"/Type": "/ExtGState", "/ca": 1, "/BM": "/Normal", "/CA": 1}
        res = {"/ProcSet": ["/PDF", "/Text"], "/Font": {}, "/Properties": {"/oc1": group},
               "/ExtGState": {"/GT255": state}}
        reader = mock.Mock(root_object={"/OCProperties": oc})
        self.assertEqual(plots._layers(reader, res), ({"/oc1": "INK"}, ["INK"]))
        oc["/D"]["/OFF"].append(group)
        with self.assertRaisesRegex(plots.Refused, "hidden_layers"):
            plots._layers(reader, res)
        oc["/D"]["/OFF"].clear()
        state["/CA"] = 0
        with self.assertRaisesRegex(plots.Refused, "transparency_or_resources"):
            plots._layers(reader, res)

    def test_graph_rejects_attachments_annotations_actions_and_opaque_metadata(self):
        def inspect(writer):
            plots._graph(PdfReader(BytesIO(encode(writer)), strict=True), "A-01", False)

        inspect(blank_document())
        w = blank_document()
        w.add_attachment("synthetic.txt", b"test only")
        with self.assertRaisesRegex(plots.Refused, "active_or_unexpected_object"):
            inspect(w)
        for key in ("/OpenAction", "/AA", "/AF", "/Metadata", "/PieceInfo", "/AcroForm",
                    "/Annots", "/ActualText", "/CropBox", "/OCMD"):
            w = blank_document()
            w.pages[0][N(key)] = DictionaryObject()
            with self.subTest(field=key), self.assertRaisesRegex(plots.Refused, "active_or_unexpected_object"):
                inspect(w)
        w = blank_document()
        w._add_object(DictionaryObject())
        with self.assertRaisesRegex(plots.Refused, "unreachable_object"):
            inspect(w)
        w = blank_document()
        w.add_metadata({"/Author": "非公开测试文字"})
        with self.assertRaisesRegex(plots.Refused, "unreviewed_string"):
            inspect(w)

    def test_bad_clipping_hidden_text_and_unexpected_drawing_operators(self):
        for data, code in ((b"3 Tr", "hidden_or_scaled_text"), (b"1 1 1 rg", "unexpected_color"),
                           (b"1 1 m 120 56 l S", "hidden_or_clipped_path"),
                           (b"0 0 m 20 0 l 12 21 l W n", "unexpected_clip"),
                           (b"/Extra Do", "operator_not_allowed"),
                           (b"% synthetic\n", "unexpected_stream")):
            w = blank_document()
            page = w.pages[0]
            stream = DecodedStreamObject()
            stream.set_data(b"0.12 0 0 0.12 0 0 cm\n"+data+b"\n")
            page[N("/Contents")] = stream
            with self.subTest(operation=data), self.assertRaisesRegex(plots.Refused, code):
                plots._operators(page, (10, 10), {}, (None, {}, {}, {}), "A-01")

    def test_public_requires_exact_names_and_pins_before_parsing(self):
        self.assertEqual(set(plots.PUBLIC_SHA256), IDS)
        self.assertEqual(len(set(plots.PUBLIC_SHA256.values())), 6)
        with workspace() as temp, mock.patch.object(plots.pypdf, "PdfReader", side_effect=AssertionError), \
                mock.patch.object(plots, "_inputs", side_effect=AssertionError), \
                mock.patch.object(plots, "_raster", side_effect=AssertionError):
            for sheet, data in self.originals.items():
                self.assertRegex(plots.PUBLIC_SHA256[sheet], r"^[a-f0-9]{64}$")
                self.assertNotEqual(plots.PUBLIC_SHA256[sheet], plots.SHEETS[sheet][1])
                with self.assertRaisesRegex(plots.Refused, "unexpected_sample_set"):
                    plots.verify_public(temp)
                (temp/(sheet+".pdf")).write_bytes(data)
            with self.assertRaisesRegex(plots.Refused, "untrusted_public_copy"):
                plots.verify_public(temp)
            # An invented local digest list cannot bless different bytes.
            (temp/"checks.json").write_text("{}", encoding="ascii")
            with self.assertRaisesRegex(plots.Refused, "unexpected_sample_set"):
                plots.verify_public(temp)

    def test_public_cli_wrong_location_and_arguments_never_fall_back_to_export(self):
        with mock.patch.object(plots, "prepare", side_effect=AssertionError), \
                mock.patch.object(Path, "lstat", side_effect=AssertionError):
            for args in (["--verify-public"], ["--verify-public", "../outside"],
                         ["--verify-public", "."], ["--verify-public", "x", "y"]):
                with self.subTest(args=args), redirect_stderr(StringIO()) as stream:
                    self.assertEqual(plots.main(args), 1)
                    self.assertIn("refused", stream.getvalue())


class Plots(_GeneralChecks, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = native_inputs()
        cls.raw = cls.originals["A-01"]

    def disposable_copies(self):
        return {sheet+".pdf": plots._rewrite(PdfReader(BytesIO(data), strict=True), sheet)
                for sheet, data in self.originals.items()}

    def test_public_verifier_uses_only_the_six_clean_files(self):
        copies = self.disposable_copies()
        with workspace() as temp, mock.patch.object(plots, "_inputs", side_effect=AssertionError), \
                mock.patch.object(plots, "_rewrite", side_effect=AssertionError), \
                mock.patch.object(plots, "_raster", side_effect=AssertionError), \
                mock.patch.object(shutil, "which", side_effect=AssertionError):
            for name, data in copies.items():
                (temp/name).write_bytes(data)
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(plots.main(["--verify-public", str(temp)]), 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report, plots.verify_public(temp.absolute()))
            self.assertEqual(report["mode"], "public_copies")
            self.assertFalse(report["source_compared"] or report["rendered"] or report["manual_approval"])
            self.assertEqual({row["id"] for row in report["sheets"]}, IDS)
            for row in report["sheets"]:
                sheet = row["id"]
                self.assertEqual(row["copy_sha256"], plots.PUBLIC_SHA256[sheet])
                page = row["page"]
                pdf = PdfReader(BytesIO(copies[sheet+".pdf"]), strict=True)
                self.assertEqual(page["layer_order"], layer_names(pdf)[1])
                self.assertEqual(page["font"]["embedded_sha256"], digest(font_bytes(pdf.pages[0])[3]))
                self.assertEqual(page["text"]["extracted_sha256"], digest(pdf.pages[0].extract_text().encode()))
            self.assertEqual({p.name: p.read_bytes() for p in temp.iterdir()}, copies)
            last = temp/"S-01.pdf"
            data = copies[last.name]
            read = plots._read
            reads = Counter()

            def changed_during_check(path):
                reads[path] += 1
                return read(path) + (b"x" if reads[path] == 2 else b"")

            with mock.patch.object(plots, "_read", side_effect=changed_during_check):
                with self.assertRaisesRegex(plots.Refused, "copy_not_identical"):
                    plots.verify_public(temp)
            # Even a late failure should prevent all parsing.
            with mock.patch.object(plots, "_inspect", side_effect=AssertionError):
                for replacement in (data[:-1], data+b"x", copies["M-01.pdf"],
                                    data[:64]+bytes([data[64] ^ 1])+data[65:]):
                    last.write_bytes(replacement)
                    with self.assertRaisesRegex(plots.Refused, "untrusted_public_copy"):
                        plots.verify_public(temp)

    def test_changed_sixth_original_fails_before_poppler_detection(self):
        read = plots._read

        def changed_last(path):
            return read(path) + (b"x" if "com-S-01-01" in path.parts else b"")

        with mock.patch.object(plots, "_read", side_effect=changed_last), \
                mock.patch.object(shutil, "which", side_effect=AssertionError):
            with self.assertRaisesRegex(plots.Refused, "untrusted_source"):
                native_inputs()

    def test_real_originals_dirty_navigation_and_exact_page_preservation(self):
        if shutil.which("pdftoppm") is None:
            raise SkipTest("pdftoppm is unavailable for the native full-page pixel comparison")
        self.assertEqual(set(self.originals), IDS)
        total = Counter()
        layer_counts = {"A-01": 12, "I-01": 6, "M-01": 14, "M-03": 14, "C-01": 15, "S-01": 14}
        for sheet, original in self.originals.items():
            with self.subTest(sheet=sheet):
                clean, audit = plots.prepare_plot(sheet, original)
                json.dumps(audit, allow_nan=False)
                old = PdfReader(BytesIO(original), strict=True)
                new = PdfReader(BytesIO(clean), strict=True)
                self.assertEqual(old.metadata.title, "OMNICAD_SHEET")
                self.assertIn("OMNICAD_SHEET", old.page_labels[0])
                self.assertEqual(old.outline[1][0].title, "OMNICAD_SHEET")
                self.assertEqual(new.metadata, {"/Title": sheet})
                self.assertEqual(new.outline, [])
                self.assertFalse(new.attachments)
                self.assertFalse(new.is_encrypted)
                self.assertEqual(set(new.trailer), {"/Root", "/Info", "/Size"})
                self.assertEqual(set(new.root_object), {"/Type", "/Pages", "/OCProperties",
                                                        "/PageLayout", "/PageMode"})
                self.assertEqual(len(new.pages), 1)
                self.assertEqual(clean.count(b"%%EOF"), 1)
                self.assertNotIn(b"OMNICAD_SHEET", clean)
                self.assertNotIn("OMNICAD_SHEET".encode("utf-16-be"), clean)
                self.assertEqual(digest(original), audit["source_sha256"])
                self.assertEqual(digest(clean), audit["copy_sha256"])
                self.assertEqual(audit["source_payload_sha256"], audit["copy_payload_sha256"])
                self.assertEqual(audit["source_bytes"], len(original))
                self.assertEqual(audit["copy_bytes"], len(clean))
                self.assertNotEqual(original, clean)
                a, b = old.pages[0], new.pages[0]
                # Accessing pypdf's cropbox property materializes a missing key.
                # Check the exact stored shape and replay before that access.
                self.assertNotIn("/CropBox", a)
                self.assertNotIn("/CropBox", b)
                self.assertEqual(plots._rewrite(old, sheet), clean)
                dims = (1224, 792) if sheet == "I-01" else (1191, 842)
                self.assertEqual(list(a.mediabox), [0, 0, *dims])
                self.assertEqual(a.mediabox, b.mediabox)
                self.assertEqual(a.cropbox, b.cropbox)
                self.assertEqual(a.rotation, b.rotation)
                self.assertEqual(a.user_unit, b.user_unit)
                self.assertEqual(a["/VP"], b["/VP"])
                self.assertNotIn("/Annots", b)
                self.assertEqual(a.extract_text(), b.extract_text())
                self.assertTrue(b.extract_text().startswith(sheet))
                self.assertEqual(a.get_contents().get_data(), b.get_contents().get_data())
                self.assertEqual(font_bytes(a), font_bytes(b))
                self.assertEqual(layer_names(old), layer_names(new))
                self.assertEqual(len(layer_names(new)[0]), layer_counts[sheet])
                self.assertFalse(new.root_object["/OCProperties"]["/D"]["/OFF"])
                self.assertEqual(render_72(original, dims), render_72(clean, dims))
                self.assertEqual(audit["source_rgb"], audit["copy_rgb"])
                self.assertEqual(audit["copy_rgb"]["rgb_pixels"], [n*3 for n in dims])
                zoom = audit["zoom"]
                self.assertEqual(zoom["source_grayscale_sha256"], zoom["grayscale_sha256"])
                self.assertNotEqual(zoom["grayscale_sha256"], zoom["without_text_sha256"])
                self.assertGreater(zoom["minimum_pixels_changed"], 0)
                self.assertEqual(sum(zoom["windows"].values()), audit["shared"]["text"]["glyphs"])
                self.assertGreater(zoom["windows"]["latin"], 0)
                self.assertEqual(zoom["windows"]["han"] > 0, sheet != "I-01")
                total.update(zoom["windows"])
        self.assertEqual(total, {"han": 199, "latin": 170, "other": 415})
        self.assertEqual(plots._inputs(), self.originals)

    def clone(self):
        writer = PdfWriter(clone_from=BytesIO(self.raw))
        writer.pdf_header = "%PDF-1.7"
        return writer

    def blocked(self, writer, reason=None):
        # Exercise the second line of defense independently of the SHA-256 gate.
        data = encode(writer)
        with self.assertRaisesRegex(plots.Refused, "untrusted_source"):
            plots.prepare_plot("A-01", data)
        with self.assertRaisesRegex(plots.Refused, reason or "."):
            plots._inspect(data, "A-01", original=True)

    def test_equivalent_rewrite_is_still_not_a_trusted_source(self):
        data = encode(self.clone())
        self.assertNotEqual(digest(data), digest(self.raw))
        _, m, _ = plots._inspect(data, "A-01", original=True)
        self.assertEqual(m["text"]["runs"], 38)
        with self.assertRaisesRegex(plots.Refused, "untrusted_source"):
            plots.prepare_plot("A-01", data)

    def test_attachments_page_notes_actions_and_forms_refused(self):
        w = self.clone()
        w.add_attachment("extra.txt", b"synthetic")
        self.blocked(w, "active_or_unexpected_object")
        w = self.clone()
        note = DictionaryObject({N("/Type"): N("/Annot"), N("/Subtype"): N("/Text"),
                                 N("/Contents"): T("internal test note")})
        w.pages[0][N("/Annots")] = ArrayObject([note])
        self.blocked(w, "active_or_unexpected_object")
        for key in ("/OpenAction", "/AA", "/AcroForm", "/Metadata", "/AF", "/PieceInfo"):
            with self.subTest(key=key):
                w = self.clone()
                w.root_object[N(key)] = DictionaryObject()
                self.blocked(w, "active_or_unexpected_object")
        w = self.clone()
        destination = w.root_object["/Outlines"]["/First"]["/First"]
        destination[N("/A")] = DictionaryObject({N("/S"): N("/URI")})
        self.blocked(w, "active_or_unexpected_object")

    def test_unexpected_scalars_or_extra_objects_refused(self):
        for key, value in (("/Author", "样例内部标记"), ("/Creator", r"AutoCAD 2023 - X:\fake\plot.dwg"),
                           ("/Title", "OMNICAD_SHEET extra")):
            with self.subTest(key=key):
                w = self.clone()
                w.add_metadata({key: value})
                self.blocked(w, "unreviewed_string")
        w = self.clone()
        w._add_object(DictionaryObject({N("/Title"): T("hidden")}))
        self.blocked(w, "unreachable_object")
        for suffix in (b"hidden", b"\nstartxref\n0\n%%EOF"):
            with self.assertRaisesRegex(plots.Refused, "revision_or_tail"):
                plots._inspect(self.raw+suffix, "A-01", original=True)

    def test_layer_off_unknown_layer_config_and_lost_binding(self):
        w = self.clone()
        oc = w.root_object["/OCProperties"]
        oc["/D"]["/OFF"].append(oc["/OCGs"][0])
        self.blocked(w, "hidden_layers")
        w = self.clone()
        w.root_object["/OCProperties"]["/OCGs"][0].get_object()[N("/Name")] = T("internal")
        self.blocked(w, "unreviewed_string")
        w = self.clone()
        w.root_object["/OCProperties"][N("/Configs")] = ArrayObject()
        self.blocked(w, "unexpected_fields")
        w = self.clone()
        props = w.pages[0]["/Resources"]["/Properties"]
        props[N("/oc1")] = props.raw_get("/oc2")
        self.blocked(w, "layer_mapping")

    def test_transparency_crop_and_lost_font_refused(self):
        w = self.clone()
        w.pages[0]["/Resources"]["/ExtGState"]["/GT255"][N("/ca")] = FloatObject(0)
        self.blocked(w, "transparency_or_resources")
        w = self.clone()
        w.pages[0][N("/CropBox")] = ArrayObject(map(NumberObject, (0, 0, 100, 100)))
        self.blocked(w, "active_or_unexpected_object")
        w = self.clone()
        cid = w.pages[0]["/Resources"]["/Font"]["/F1"]["/DescendantFonts"][0].get_object()
        del cid["/FontDescriptor"]["/FontFile2"]
        self.blocked(w)

    def test_unidentified_rights_information_is_not_silently_stripped(self):
        w = self.clone()
        w.add_metadata({"/Copyright": "Synthetic rights notice"})
        self.blocked(w, "unreviewed_string")
        w = self.clone()
        w.root_object["/Outlines"]["/First"][N("/Title")] = T("Synthetic drawing credit")
        self.blocked(w, "unreviewed_string")

    def test_hidden_text_off_page_and_unreviewed_cid_runs(self):
        for old, new, reason in (
                (b"0 Tr", b"3 Tr", "hidden_or_scaled_text"),
                (b"0 0 0 rg", b"1 1 1 rg", "unexpected_color"),
                (b"613 6287 Tm", b"-1000 6287 Tm", "clipped_glyph"),
                (b"0 Tc", b"5 Tc", "hidden_or_scaled_text"),
                (b"<6fd4", b"<6fc0", "incomplete_paint"),
                (b"<6fd46fc0", b"<6fc06fd4", "unreviewed_text"),
                (b"0 Tc", b"% synthetic comment\n0 Tc", "unexpected_stream"),
                (b"0 Tc", b"0 0 0 0 0 0 cm 0 Tc", "operator_not_allowed")):
            with self.subTest(reason=reason):
                w = self.clone()
                obj = w.pages[0]["/Contents"][1].get_object()
                raw = obj.get_data()
                self.assertIn(old, raw)
                obj.set_data(raw.replace(old, new, 1))
                self.blocked(w, reason)

    def test_full_page_hash_and_coverage_fail_closed(self):
        with mock.patch.object(plots, "_full_page", side_effect=[{"sha256": "a"}, {"sha256": "b"}]):
            with self.assertRaisesRegex(plots.Refused, "changed_page_pixels"):
                plots.prepare_plot("A-01", self.raw)
        reader, _, _ = plots._inspect(self.raw, "A-01", original=True)
        old = memoryview(b"\xff"*64)
        windows = [("A", 0, 0, 1, 1), ("字", 1, 0, 2, 1)]
        with mock.patch.object(plots, "_raster", return_value=old):
            with self.assertRaisesRegex(plots.Refused, "no_visible_glyph_difference"):
                plots._visibility(self.raw, reader, "A-01", (2, 2), windows)
        with mock.patch.object(plots, "_raster", side_effect=[memoryview(b"\0"*64), old]):
            with self.assertRaisesRegex(plots.Refused, "overlapping_glyph_windows"):
                plots._visibility(self.raw, reader, "A-01", (2, 2), windows[:1]*2)

    def test_no_publish_after_failure_or_changed_original(self):
        with mock.patch.object(plots, "prepare_plot", side_effect=plots.Refused("blocked")), \
                mock.patch.object(plots, "_publish") as publish:
            with self.assertRaisesRegex(plots.Refused, "blocked"):
                plots.prepare()
            publish.assert_not_called()
        with mock.patch.object(plots, "_inputs", side_effect=[self.originals, {}]), \
                mock.patch.object(plots, "prepare_plot", return_value=(b"", {})), \
                mock.patch.object(plots, "_publish") as publish:
            with self.assertRaisesRegex(plots.Refused, "input_changed"):
                plots.prepare()
            publish.assert_not_called()
