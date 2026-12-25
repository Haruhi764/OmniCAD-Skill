"""Exact, locally authorized TrueType faces. Never ask a renderer to substitute."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import ExitStack, contextmanager
from io import BytesIO
from math import isfinite
from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT

from ezdxf.fonts import fonts
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont, TTLibError

from .ink_bounds_geometry import outline_bounds


class Unverified(Exception):
    def __init__(self, reason, **evidence):
        self.reason = reason
        self.evidence = evidence


class _Pen(BasePen):
    """BasePen decomposes composites and inserts implicit on-curve points."""
    def __init__(self, glyphs):
        super().__init__(glyphs)
        self.skipMissingComponents = False
        self.segments = []
        self.start = self.pos = None

    def _moveTo(self, point):
        self.start = self.pos = point

    def _record(self, *points):
        if len(self.segments) >= 2048:
            raise Unverified("complex_glyph")
        self.segments.append((self.pos, *points))
        self.pos = points[-1]

    def _lineTo(self, point):
        if self.pos != point:
            self._record(point)

    def _qCurveToOne(self, control, end):
        self._record(control, end)

    def _curveToOne(self, p1, p2, end):
        raise Unverified("non_quadratic_outline")

    def _closePath(self):
        self._lineTo(self.start)

    def _endPath(self):
        raise Unverified("open_glyph_contour")


class Face:
    """Caches are local to one inspection, independent of ezdxf's fallback caches."""
    def __init__(self, font, name, source, spend):
        excluded = ("CFF ", "CFF2", "fvar", "VARC", "COLR", "CBDT", "SVG ", "sbix")
        if "glyf" not in font or any(tag in font for tag in excluded):
            raise Unverified("unsupported_font_outline")
        self.name, self.source = name, source
        self.spend = spend
        self.cmap = font.getBestCmap() or {}
        self.notdef = font.getGlyphOrder()[0]
        self.metrics = font["hmtx"].metrics
        self.glyphs = font.getGlyphSet()
        self.raw = OrderedDict()
        self.boxes = OrderedDict()
        self.segment_count = 0
        self.draws = 0
        # Match the A/x/p convention of ezdxf.fonts.ttfonts.TTFontRenderer,
        # but never use a replacement glyph for any of these measurements.
        identity = (1., 0., 0., 1.)
        if not all(self.has(c) for c in "Axp"):
            raise Unverified("missing_metric_glyph")
        a, x, p = (self.box(c, identity) for c in "Axp")
        if not a or not x or not p:
            raise Unverified("missing_metric_outline")
        self.base = x[1]
        self.cap = a[3]-self.base
        self.x_height = x[3]-self.base
        self.descent = self.base-p[1]
        if self.cap <= 0 or self.descent < 0 or self.x_height <= 0:
            raise Unverified("invalid_font_metrics")

    def has(self, char):
        name = self.cmap.get(ord(char))
        return (name not in (None, ".notdef", self.notdef)
                and name in self.metrics and name in self.glyphs)

    def advance(self, char):
        return self.metrics[self.cmap[ord(char)]][0]

    def outline(self, char):
        if char in self.raw:
            self.raw.move_to_end(char)
            return self.raw[char]
        pen = _Pen(self.glyphs)
        self.glyphs[self.cmap[ord(char)]].draw(pen)
        self.draws += 1
        if not pen.segments and not char.isspace():
            raise Unverified("missing_outline", codepoint=f"U+{ord(char):04X}")
        self.segment_count += len(pen.segments)
        self.raw[char] = pen.segments
        while self.segment_count > 16000 or len(self.raw) > 512:
            self.segment_count -= len(self.raw.popitem(last=False)[1])
        return pen.segments

    def box(self, char, matrix):
        key = char, matrix
        if key not in self.boxes:
            segments = self.outline(char)
            self.spend(len(segments))
            bounds = outline_bounds(segments, matrix)
            if bounds is not None and not all(map(isfinite, bounds)):
                raise Unverified("nonfinite_outline")
            self.boxes[key] = bounds
            if len(self.boxes) > 4096:
                self.boxes.popitem(last=False)
        else:
            self.boxes.move_to_end(key)
        return self.boxes[key]


@contextmanager
def _system_face(name, budget):
    # The DXF may be untrusted. Only an exact cache entry under the installed
    # system font directory may be opened. Do not search user directories.
    manager = fonts.font_manager
    if not manager.has_font(name):
        raise Unverified("font_missing")
    cache = getattr(manager, "_font_cache", None)
    if cache is None:
        raise Unverified("font_origin_unavailable")
    path = Path(cache[name].file_path)
    if path.name.casefold() != name.casefold():
        raise Unverified("substitution_blocked")
    if not path.is_absolute() or path.parent != Path("C:/Windows/Fonts"):
        raise Unverified("font_origin_not_allowed")
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT or path.resolve() != path:
        raise Unverified("font_origin_not_allowed")
    budget(info.st_size)
    font = TTFont(path, lazy=True)
    try:
        yield font
    finally:
        font.close()
        # Lazy cmap subtables refer back to the owner. Release large glyf/hmtx
        # tables between drawings, even before cyclic GC. System faces only.
        font.tables.clear()


class Fonts:
    def __init__(self, stack, supplied, spend):
        self.stack, self.loaded, self.failed = stack, {}, {}
        self.spend = spend
        self.system_bytes = 0
        self.supplied = {}
        if supplied is not None:
            if not isinstance(supplied, dict) or len(supplied) > 4:
                raise ValueError("Expected up to four caller-supplied in-memory TrueType faces")
            for key, font in supplied.items():
                if (not isinstance(key, str) or len(key) > 160 or not key.lower().endswith(".ttf")
                        or not key.isprintable() or any(c in key for c in "/\\:")
                        or not isinstance(font, TTFont) or key.casefold() in self.supplied
                        or font.reader is not None and not isinstance(getattr(font.reader, "file", None), BytesIO)):
                    raise ValueError("Expected distinct bare .ttf names and in-memory TTFont objects")
                self.supplied[key.casefold()] = font

    def charge_system_bytes(self, size):
        if self.system_bytes + size > 48 << 20:
            raise Unverified("font_size_limit")
        self.system_bytes += size

    def resolve(self, doc, entity):
        if entity.dxf.style not in doc.styles:
            raise Unverified("missing_text_style")
        style = doc.styles.get(entity.dxf.style)
        s = style.dxf
        if s.bigfont or style.is_vertical_stacked or style.is_shape_file:
            raise Unverified("unsupported_text_style")
        if s.oblique or s.width != 1 or s.generation_flags or style.has_extended_font_data:
            raise Unverified("unresolved_style_transform_or_face")
        name = s.font
        if not name or not isinstance(name, str):
            raise Unverified("font_not_declared")
        if len(name) > 160 or any(c in name for c in "/\\:") or not name.isprintable():
            raise Unverified("external_font_path_blocked")
        key = name.casefold()
        if not key.endswith(".ttf"):
            reason = "collection_face_unspecified" if key.endswith(".ttc") else "unsupported_font_type"
            raise Unverified(reason, font=name)
        if key in self.failed:
            raise Unverified(self.failed[key], font=name)
        if key not in self.loaded:
            if len(self.loaded) >= 4:
                raise Unverified("face_limit")
            try:
                with ExitStack() as attempt:
                    if key in self.supplied:
                        font, source = self.supplied[key], "caller_supplied"
                    else:
                        font = attempt.enter_context(_system_face(name, self.charge_system_bytes))
                        source = "installed_system"
                    self.loaded[key] = Face(font, name, source, self.spend)
                    self.stack.enter_context(attempt.pop_all())
            except Unverified as exc:
                self.failed[key] = exc.reason
                raise Unverified(exc.reason, font=name) from exc
            except (AttributeError, LookupError, OSError, TTLibError, ValueError, RecursionError) as exc:
                self.failed[key] = "font_unreadable"
                raise Unverified("font_unreadable", font=name) from exc
        return self.loaded[key]
