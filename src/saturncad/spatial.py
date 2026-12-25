"""Read-only 2D broad phase for independent drafting checks.

Bounds are closed and queries expand, never shrink. The caller still runs
the original narrow-phase predicate. No rounding to buckets or drawing units.
"""
from __future__ import annotations
from collections.abc import Iterable, Iterator
from operator import itemgetter


def envelope(a, b):
    return min(a.x,b.x), min(a.y,b.y), max(a.x,b.x), max(a.y,b.y)


def union(bounds):
    boxes = list(bounds)
    return (min(map(itemgetter(0), boxes)), min(map(itemgetter(1), boxes)),
            max(map(itemgetter(2), boxes)), max(map(itemgetter(3), boxes)))


def _pack(rows):
    x0,y0,x1,y1 = union(row[:4] for row in rows)
    if len(rows) <= 12:
        return (x0,y0,x1,y1,rows,None)
    axis = int(y1-y0 > x1-x0)
    rows.sort(key=lambda r: r[axis]+r[axis+2])
    mid = len(rows)//2
    return (x0,y0,x1,y1,_pack(rows[:mid]),_pack(rows[mid:]))


class BoxIndex:
    """Immutable bounding-volume hierarchy returning original input indices."""

    __slots__ = ("root",)

    def __init__(self, boxes: Iterable[tuple]):
        rows = [(x0,y0,x1,y1,i) for i,(x0,y0,x1,y1) in enumerate(boxes)]
        self.root = _pack(rows) if rows else None

    def query(self, box, tol=0.) -> Iterator[int]:
        if self.root is None:
            return
        x0,y0,x1,y1 = box
        x0 -= tol
        y0 -= tol
        x1 += tol
        y1 += tol
        pending = [self.root]
        while pending:
            a,b,c,d,left,right = pending.pop()
            if a>x1 or c<x0 or b>y1 or d<y0:
                continue
            if right is not None:
                pending.append(right)
                pending.append(left)
            else:
                for u,v,w,h,i in left:
                    if u<=x1 and w>=x0 and v<=y1 and h>=y0:
                        yield i


def candidate_pairs(boxes, tol=0.):
    """Sweep on the wider axis. Use the tree if a dense slab remains active."""
    if not boxes:
        return
    x0,y0,x1,y1 = union(boxes)
    axis = int(y1-y0 > x1-x0)
    other = 1-axis
    order = sorted(range(len(boxes)),key=lambda i: boxes[i][axis])
    for position,i in enumerate(order):
        box = boxes[i]
        end = box[axis+2]+tol
        floor,ceil = box[other]-tol,box[other+2]+tol
        if position+64 < len(order) and boxes[order[position+64]][axis] <= end:
            # Long spans or highly non-uniform clustering. Each remaining
            # box only queries later sweep positions, so no pair is repeated.
            remaining = order[position:]
            index = BoxIndex(boxes[key] for key in remaining)
            for offset,k in enumerate(remaining):
                for j in index.query(boxes[k],tol):
                    if j > offset:
                        yield k,remaining[j]
            return
        for row in range(position+1,len(order)):
            j = order[row]
            nxt = boxes[j]
            if nxt[axis] > end:
                break
            if nxt[other] <= ceil and nxt[other+2] >= floor:
                yield i,j
