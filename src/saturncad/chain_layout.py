"""Second-pass alignment of explicitly declared chains. Model geometry is immutable."""
from __future__ import annotations

from dataclasses import dataclass
import math

from ezdxf.math import Vec2

from . import omnigb
from .planning import Bundle, solve


@dataclass(frozen=True)
class Rail:
    name: str
    pieces: tuple
    outer: str | None
    normal: Vec2
    origin: Vec2

    @property
    def keys(self):
        return self.pieces + ((self.outer,) if self.outer is not None else ())

    def levels(self, specs):
        return [(Vec2(specs[key]["base"])-self.origin).dot(self.normal) for key in self.keys]

    def score(self, levels, pitch, tol):
        lanes = levels[:-1] if self.outer is not None else levels
        splits = sum(abs(x-y)>tol for x,y in zip(lanes,lanes[1:]))
        inversions = 0
        if self.outer is not None:
            outer = levels[-1]
            inversions = sum(outer*x<=0 or abs(outer)-abs(x)<pitch-tol for x in lanes)
        return splits, inversions


def _groups(chains, planned, specs, tol):
    groups, reasons = [], {}
    seen=set()
    for item in chains:
        pieces=tuple(item["dimensions"])
        outer=item.get("total")
        origin=Vec2(specs[pieces[0]]["start"])
        axis=Vec2.from_angle(omnigb.axis(specs[pieces[0]]))
        group=Rail(item["id"],pieces,outer,axis.orthogonal(),origin)
        members=set(group.keys)
        if not members<=planned:
            reasons[group.name]="outside_move_scope"
        elif seen & members or len(members)!=len(group.keys):
            reasons[group.name]="overlapping_groups"
        elif any(abs(axis.det(Vec2.from_angle(omnigb.axis(specs[k]))))>1e-9 or
                 any(abs((Vec2(specs[k][field])-origin).dot(group.normal))>tol
                     for field in ("start","end")) for k in members):
            reasons[group.name]="different_datums"
        else:
            groups.append(group)
            seen.update(members)
    return groups,reasons


def _preferences(group, specs, pitch, max_lanes, tol):
    """Prefer the least disruption to the approved placement among coherent tiers."""
    current=group.levels(specs)
    outer=group.outer is not None
    levels=set()
    peers=current[:-1] if outer else current
    # Reuse a currently occupied lane if possible. A blended average can move
    # every annotation, even when one existing level works for the whole chain.
    bases={v for v in peers if pitch-tol<=abs(v)<=max_lanes*pitch+tol}
    bases.update(sign*i*pitch for sign in (-1,1) for i in range(1,max_lanes+1))
    for y in bases:
        if not outer:
            levels.add((y,None))
            continue
        if current[-1]*y>0 and abs(current[-1])-abs(y)>=pitch-tol:
            levels.add((y,current[-1]))
        for extra in (1,2,3):
            farther=y+math.copysign(pitch*extra,y)
            if abs(farther)<=pitch*max_lanes+tol:
                levels.add((y,farther))

    def expanded(pair):
        return [pair[0]]*len(group.pieces)+([pair[1]] if outer else [])

    def priority(pair):
        distances=[abs(a-b) for a,b in zip(current,expanded(pair))]
        return (sum(v>tol for v in distances),math.fsum(distances),
                abs(pair[0]),abs(pair[1] or 0),pair[0],pair[1] or 0.)
    for pair in sorted(levels,key=priority):
        yield expanded(pair)


def balance(chains, order, specs, initial, stream, dimension_at, *, scale, pitch, max_lanes, tol,
            budget=4096):
    """Treat a coherent chain as one candidate without losing its individual ink.

    The first solution remains a valid fallback. Every alternative is measured
    by the same native-entity renderer; alternatives are never committed in part.
    """
    first=dict(zip(order,initial))
    groups,reasons=_groups(chains,set(order),specs,tol)

    def assess(chosen):
        splits=inversions=0
        for group in groups:
            levels=[(Vec2(chosen[k].value)-group.origin).dot(group.normal) for k in group.keys]
            a,b=group.score(levels,pitch,tol)
            splits+=a
            inversions+=b
        distances=[Vec2(chosen[k].value).distance(Vec2(specs[k]["base"]))/scale
                   for k in order if "base" in specs[k]]
        return dict(chain_breaks=splits,totals_inside_or_too_close=inversions,
                    moved_dimensions=sum(d*scale>tol for d in distances),
                    displacement_paper_mm=math.fsum(distances))

    report={"before":assess(first),"groups":[g.name for g in groups],
            "excluded":reasons,"accepted":False,"budget":budget,"option_probes":0}
    report["after"]=report["before"]
    if not (report["before"]["chain_breaks"] or report["before"]["totals_inside_or_too_close"]):
        return initial,report

    def variants(group):
        previous=group.levels(specs)
        for targets in _preferences(group,specs,pitch,max_lanes,tol):
            bundle=[]
            for key,y,old in zip(group.keys,targets,previous):
                if report["option_probes"]>=budget:
                    report["limited"]=True
                    break
                report["option_probes"]+=1
                base=Vec2(specs[key]["base"])+group.normal*(y-old)
                part=dimension_at(key,base)
                if part is None:
                    break
                bundle.append(part)
            else:
                candidate=Bundle.make(bundle,tol)
                if candidate is not None:
                    yield candidate
            if report.get("limited"):
                break
        # An already safe layout is always preferable to a forced collision.
        original=Bundle.make([first[k] for k in group.keys],tol)
        if original is not None:
            yield original

    def others(key):
        yield first[key]
        for option in stream(key):
            if option.value!=first[key].value:
                yield option

    grouped={k for group in groups for k in group.keys}
    singles=[k for k in order if k not in grouped]
    streams=[variants(g) for g in groups]+[others(k) for k in singles]
    selected,_,trace=solve(streams,tol,budget=max(budget,len(order)*4))
    report["search"]=trace
    if selected is None:
        return initial,report
    improved=dict(zip(singles,selected[len(groups):]))
    for group,bundle in zip(groups,selected):
        improved.update(zip(group.keys,bundle.members))
    score=assess(improved)
    def priority(s):
        return (s["chain_breaks"],s["totals_inside_or_too_close"],s["moved_dimensions"],
                s["displacement_paper_mm"])
    if priority(score)<priority(report["before"]):
        report.update(after=score,accepted=True)
        return [improved[k] for k in order],report
    return initial,report
