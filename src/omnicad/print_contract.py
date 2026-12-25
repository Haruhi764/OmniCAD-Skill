"""Compare the effective plot of a generated 2-D job to its drawing contract.

Only the three built-in, simple linetypes are part of the authoring contract.
Do not infer plotter behaviour, physical legibility or arbitrary CTB/STB state.
"""
from math import dist, isclose

from ezdxf.lldxf.const import (VSF_FRONT_CLIPPING, VSF_BACK_CLIPPING,
                               VSF_NON_RECTANGULAR_CLIPPING)


# Perspective and switched-off view, plus the three DXF clipping flags.
UNSUPPORTED_VIEW = 1 | 131072 | VSF_FRONT_CLIPPING | VSF_BACK_CLIPPING | VSF_NON_RECTANGULAR_CLIPPING


def by_layer(entity):
    # Frequent absent defaults in ezdxf otherwise require several dynamic
    # lookups per line. Inspect stored attributes once for these two classes.
    if entity.dxftype() in ("LINE","CIRCLE"):
        a=entity.dxfattribs()
        return (a.get("color",256)==256 and a.get("lineweight",-1)==-1
                and a.get("linetype","BYLAYER").upper()=="BYLAYER"
                and not a.get("invisible",0) and "true_color" not in a
                and "transparency" not in a and isclose(a.get("ltscale",1.),1.,rel_tol=1e-10))
    a=entity.dxf
    return (a.color==256 and a.lineweight==-1 and a.linetype.upper()=="BYLAYER"
            and not a.invisible and not a.hasattr("true_color") and entity.is_transparency_by_layer
            and isclose(a.ltscale,1.,rel_tol=1e-10))


def decoration(entity,tolerance):
    a=entity.dxf
    return (by_layer(entity)
            and (not a.hasattr("extrusion") or dist(a.extrusion,(0.,0.,1.))<=1e-10)
            and (not a.hasattr("thickness") or abs(a.thickness)<=tolerance))


def matches_pattern(doc,name,mm_per_unit):
    # Signed stroke lengths and phase order are observable. A matching sum
    # alone cannot distinguish a long dash from its short neighbour.
    expected={"CONTINUOUS":(0,), "CENTER":(30,18,-4,4,-4), "DASHED":(18,12,-6)}[name]
    if name not in doc.linetypes:
        return False
    tags=doc.linetypes.get(name).pattern_tags.tags
    fields=[(code,value) for code,value in tags if code!=74 or value!=0]
    if len(fields)!=len(expected)+2 or fields[:2]!=[(72,65),(73,len(expected)-1)]:
        return False
    return all(code==(40 if i==0 else 49) and isclose(value*mm_per_unit,want,rel_tol=1e-10)
               for i,((code,value),want) in enumerate(zip(fields[2:],expected)))


def viewport_overrides(doc, layers, handle):
    """Only changed effective properties of declared job layers matter."""
    for name in layers:
        if name not in doc.layers:
            continue  # missing layers are separately blocked
        layer=doc.layers.get(name)
        overrides=layer.get_vp_overrides()
        if not overrides.has_overrides(handle):
            continue
        if (overrides.get_color(handle)!=layer.color or overrides.get_rgb(handle)!=layer.rgb
                or overrides.get_lineweight(handle)!=layer.dxf.lineweight
                or overrides.get_linetype(handle).casefold()!=layer.dxf.linetype.casefold()
                or overrides.get_transparency(handle)!=layer.transparency):
            yield name
