"""An ezdxf-only companion. The reference SATURNCAD_SHEET remains single-view."""
import math

from ezdxf.enums import TextEntityAlignment
from saturncad import dxf

from .sheet import box

LAYOUT = "M-01V"
# Centres and sizes on paper, target in the M-01 model, paper/model magnification.
VIEWS = (
    ((210, 195), (358, 118), (192, 151), 1),
    ((111.5, 72), (184, 90), (99, 47), 1.5),
    ((308.5, 72), (184, 90), (283.5, 47), 2),
)
# Suppress only model annotation for the detail sheet, never freeze it globally.
HIDDEN = {"INK", "KEY", "MARK", "NOTE", "GUIDE", "DIM"}


def add_layout(doc):
    page = doc.layouts.new(LAYOUT)
    page.page_setup(size=(420, 297), margins=(0, 0, 0, 0), units="mm", device="DWG To PDF.pc3")

    def title(point, text, height=3.3, layer="KEY"):
        obj = page.add_text(text, dxfattribs={"height": height, "layer": layer, "style": dxf.FONT_STYLE})
        obj.set_placement(point, align=TextEntityAlignment.MIDDLE_CENTER)

    page.add_lwpolyline(box(10, 10, 400, 277), close=True, dxfattribs={"layer": "EDGE"})
    page.add_line((19, 262), (401, 262), dxfattribs={"layer": "KEY"})
    page.add_line((210, 20), (210, 114), dxfattribs={"layer": "MUTE"})
    title((36, 274), LAYOUT, 4.6, "MARK")
    title((112, 274), "双轮毂摇臂局部剖面", 5.5, "INK")
    title((350, 274), "毫米    分视图比例", 3.2, "INK")
    title((210, 128), "正视图    1 : 1")
    title((111.5, 19), "大端剖面    3 : 2")
    title((308.5, 19), "小端剖面    2 : 1")
    for number, (centre, size, model, ratio) in enumerate(VIEWS, 2):
        view = page.add_viewport(center=centre, size=size, view_center_point=model,
                                 view_height=size[1]/ratio, status=number,
                                 dxfattribs={"layer": dxf.VIEW_LAYER, "flags": 16384})
        for name in sorted(HIDDEN):
            view.freeze(name)
    doc.layouts.set_active_layout(LAYOUT)
    return doc


def check_layout(doc):
    page = doc.layouts.get(LAYOUT)
    views = sorted((v for v in page.query("VIEWPORT") if v.dxf.id != 1), key=lambda v: v.dxf.status)
    if len(views) != 3 or doc.layouts.active_layout().name != LAYOUT or doc.layers.get(dxf.VIEW_LAYER).dxf.plot:
        raise ValueError("M-01V layout, viewport count or plotting layer")
    for viewport, (centre, size, model, ratio) in zip(views, VIEWS):
        v = viewport.dxf
        if (v.status <= 0 or v.layer != dxf.VIEW_LAYER or v.flags != 16384 or v.view_height <= 0
                or set(viewport.frozen_layers) != HIDDEN or not math.isclose(v.height/v.view_height, ratio)
                or math.dist(tuple(v.center)[:2], centre) > 1e-6 or math.dist((v.width, v.height), size) > 1e-6
                or math.dist(tuple(v.view_center_point)[:2], model) > 1e-6):
            raise ValueError("M-01V viewport geometry, scale, lock or layer state")
