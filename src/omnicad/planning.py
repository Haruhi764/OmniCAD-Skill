"""Finite-domain annotation placement with conflict-directed backtracking.

Each item exposes a lazy, preference-ordered stream of collision-free options
relative to fixed ink. A failed item can evict earlier choices responsible for
the failure. A bounded search never commits a partial layout.
"""
from __future__ import annotations

from dataclasses import dataclass

from .spatial import BoxIndex, candidate_pairs, envelope, union


@dataclass(frozen=True)
class Option:
    value: list
    strokes: tuple
    box: tuple | None
    extent: tuple

    @classmethod
    def make(cls, value, strokes, box=None):
        strokes = tuple(strokes)
        bounds = [envelope(a,b) for a,b,_ in strokes]
        if box:
            bounds.append(envelope(*box))
        return cls(value,strokes,box,union(bounds))


@dataclass(frozen=True)
class Bundle:
    members: tuple
    extent: tuple
    index: BoxIndex

    @classmethod
    def make(cls, members, tol):
        boxes=[m.extent for m in members]
        for i,j in candidate_pairs(boxes,tol):
            if _clash(members[i],members[j],tol):
                return None
        return cls(tuple(members),union(boxes),BoxIndex(boxes))


def _clash(first,second,tol):
    if isinstance(first,Bundle):
        if isinstance(second,Bundle):
            return any(_clash(first,piece,tol) for piece in second.members)
        return any(_clash(first.members[i],second,tol) for i in first.index.query(second.extent,tol))
    if isinstance(second,Bundle):
        return _clash(second,first,tol)
    from .draft_layout import overlaps, segment_hits_box, stroke_collision
    if first.box and second.box and overlaps(first.box,second.box,tol):
        return True
    for source,target in ((first,second),(second,first)):
        if target.box and any(segment_hits_box(a,b,target.box,tol) for a,b,_ in source.strokes):
            return True
    return any(stroke_collision(s,t,tol) for s in first.strokes for t in second.strokes)


class FixedInk:
    """Single broad phase for fixed objects. Queries use the exact local predicates."""

    def __init__(self, strokes, labels, hatches, tolerance):
        self.strokes, self.labels, self.hatches = strokes, labels, hatches
        self.tol = tolerance
        self.lines = BoxIndex(envelope(s[0],s[1]) for s,_ in strokes)
        self.text = BoxIndex(envelope(*box) for box in labels)
        self.fills = BoxIndex(h.extent for h in hatches)

    def clear(self, option):
        from .draft_layout import extension_hits_outline, overlaps, segment_hits_box, stroke_collision
        tol = self.tol
        if option.box:
            box = option.box
            area = envelope(*box)
            if any(overlaps(box,self.labels[i],tol) for i in self.text.query(area,tol)):
                return False
            for i in self.lines.query(area,tol):
                (a,b,_),_ = self.strokes[i]
                if segment_hits_box(a,b,box,tol):
                    return False
            if any(self.hatches[i].hits_box(box,tol) for i in self.fills.query(area,tol)):
                return False
        for stroke in option.strokes:
            a,b,_ = stroke
            area = envelope(a,b)
            for i in self.lines.query(area,tol):
                edge,outline = self.strokes[i]
                if stroke_collision(stroke,edge,tol) or (outline and extension_hits_outline(stroke,edge,tol)):
                    return False
            if any(segment_hits_box(a,b,self.labels[i],tol) for i in self.text.query(area,tol)):
                return False
            if any(self.hatches[i].hits(a,b,tol,stroke[2]) for i in self.fills.query(area,tol)):
                return False
        return True


class _Prefix:
    """Logarithmic collection of immutable indices for the assigned prefix."""
    def __init__(self, tol):
        self.tol = tol
        self.options = []
        self.trees = {}

    def push(self, candidate):
        self.options.append(candidate)
        n = len(self.options)
        size = n & -n
        if size >= 16:
            self.trees[n] = BoxIndex(o.extent for o in self.options[n-size:])

    def pop_to(self, start):
        while len(self.options) > start:
            self.trees.pop(len(self.options),None)
            self.options.pop()

    def blocker(self, option):
        end = len(self.options)
        while end:
            size = end & -end
            start = end-size
            tree = self.trees.get(end)
            offsets = tree.query(option.extent,self.tol) if tree else range(size)
            for index in offsets:
                current = self.options[start+index]
                a,b,c,d = current.extent
                x,y,u,v = option.extent
                gap = self.tol
                if a>u+gap or b>v+gap or c<x-gap or d<y-gap:
                    continue
                if _clash(current,option,self.tol):
                    return start+index
            end = start
        return None


class _Choices:
    def __init__(self, candidates):
        self.stream = iter(candidates)
        self.known = []

    def get(self, index):
        if index == len(self.known):
            option = next(self.stream,None)
            if option is None:
                return None
            self.known.append(option)
        return self.known[index]


def solve(streams, tol, *, budget):
    """Learn the responsible prefix, jump past unrelated choices and retry.

    For each rejected option a single preceding blocker suffices. If an item
    runs out, at least one of those blockers must change. The caller can
    distinguish a proved empty domain from a bounded, inconclusive search.
    """
    domains = [_Choices(s) for s in streams]
    prefix = _Prefix(tol)
    next_choice = [0]*len(domains)
    conflicts = [set() for _ in domains]
    evidence = {"candidate_visits":0,"backjumps":0,"budget":budget,"complete":False}
    depth = 0
    while depth < len(domains):
        if evidence["candidate_visits"] >= budget:
            evidence["reason"]="search_budget"
            return None,depth,evidence
        evidence["candidate_visits"] += 1
        option = domains[depth].get(next_choice[depth])
        if option is not None:
            next_choice[depth] += 1
            other = prefix.blocker(option)
            if other is not None:
                conflicts[depth].add(other)
                continue
            prefix.push(option)
            depth += 1
            continue
        if not conflicts[depth]:
            evidence["reason"]="no_feasible_combination"
            return None,depth,evidence
        target = max(conflicts[depth])
        evidence["backjumps"] += 1
        conflicts[target].update(conflicts[depth]-{target})
        prefix.pop_to(target)
        for i in range(target+1,depth+1):
            next_choice[i]=0
            conflicts[i].clear()
        depth = target
    evidence["complete"]=True
    return prefix.options,None,evidence
