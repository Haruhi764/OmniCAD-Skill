"""Planar material regions. Circular arcs remain arcs up to the decision.

Parity uses half-open intervals between y extrema. Stationary line/arc and
arc/arc distances are tested in addition to endpoint projections. The BBox
index only rejects disjoint candidates. Distances are in model units.
"""
from cmath import phase
from fractions import Fraction
import math

from ezdxf.math import Vec2

from .region_precision import SegmentCuts
from .spatial import BoxIndex, candidate_pairs, union
from .topology_geometry import Edge, contacts, cross, dot, unit, _orientation
from .topology_entities import Budget, Limit, bulged, paths


def xy(p):
    return complex(p[0],p[1])


def distance(edge, p):
    a,b=edge.a,edge.b
    if edge.center is not None:
        if edge.contains_angle(p,edge.epsilon):
            return abs(abs(p-edge.center)-edge.radius)
    else:
        delta=b-a
        if 0 <= dot(delta,p-a) <= dot(delta,delta) and delta:
            return abs(cross(delta,p-a))/abs(delta)
    return min(abs(a-p),abs(b-p))


def _within(edge,p,tol,probe=None):
    """Closed distance test. Pay for exact binary arithmetic only near a tie."""
    d=distance(edge,p)
    a,b=edge.a,edge.b
    if edge.center is not None:
        if (probe is not None and abs(d-tol)<=16*math.ulp(max(abs(p),edge.radius,tol))
                and edge.contains_angle(p,edge.epsilon)):
            return probe.in_radial_band(edge,tol)
        return d<=tol
    scale=max(abs(p-a),abs(p-b),tol)
    if probe is not None:
        scale=max(scale,abs(p))
    if abs(d-tol)>16*math.ulp(scale) or p==a or p==b:
        return d<=tol
    if a.real==b.real or a.imag==b.imag:
        if d==0:
            return True
    x,y=Fraction(b.real)-Fraction(a.real),Fraction(b.imag)-Fraction(a.imag)
    px,py=probe.exact_sample() if probe is not None else (Fraction(p.real),Fraction(p.imag))
    u,v=px-Fraction(a.real),py-Fraction(a.imag)
    projection=x*u+y*v
    limit=Fraction(tol)**2
    squared=x*x+y*y
    if projection<=0:
        return u*u+v*v<=limit
    if projection>=squared:
        return (u-x)**2+(v-y)**2<=limit
    return (x*v-y*u)**2<=limit*squared


def _near(e, f, tol):
    """For disjoint finite arcs an interior extremum has a common normal."""
    if any(_within(e,p,tol) for p in (f.a,f.b)) or any(_within(f,p,tol) for p in (e.a,e.b)):
        return True
    if e.center is None:
        e,f=f,e
    if e.center is None:
        return False
    axis = (1j*(f.b-f.a) if f.center is None else f.center-e.center)
    if not axis:
        return False  # concentric intervals already covered by the endpoints
    radial=axis/abs(axis)*e.radius
    return any(e.contains_angle(p,e.epsilon) and _within(f,p,tol)
               for p in (e.center+radial,e.center-radial))


def _vertical_pieces(e):
    """Yield y-monotone parts of a circular arc with the sign of the x root."""
    c,r=e.center,e.radius
    start=phase(e.a-c)
    sign=1 if e.turn>0 else -1
    stops=[(0.,e.a.imag),(abs(e.turn),e.b.imag)]
    for theta,side in ((math.pi/2,1),(-math.pi/2,-1)):
        progress=((theta-start)*sign)%math.tau
        if 0<progress<abs(e.turn):
            stops.append((progress,c.imag+side*r))
    stops.sort()
    for (t0,y0),(t1,y1) in zip(stops,stops[1:]):
        if y0!=y1:
            yield y0,y1,1 if (y1-y0)*sign>0 else -1


def _right(e, p):
    """Parity of intersections of the strictly positive X ray."""
    if e.center is None:
        if (e.a.imag>p.imag)==(e.b.imag>p.imag):
            return False
        side=_orientation(e.a,e.b,p)
        return (side>0)==(e.b.imag>e.a.imag)
    dx=p.real-e.center.real
    dy=abs(p.imag-e.center.imag)
    root=math.sqrt(max(0.,(e.radius-dy)*(e.radius+dy)))
    return bool(sum((y0>p.imag)!=(y1>p.imag) and dx<direction*root
                    for y0,y1,direction in _vertical_pieces(e))%2)


def _point_location(edges, indices, p, tol, joins=None, probe=None):
    interior=False
    for index in indices:
        e=edges[index]
        if _within(e,p,tol,probe):
            return 0
        if _right(e,p):
            interior=not interior
        # DXF arc endpoints come from angles, adjacent vertices can be
        # explicit. Close only their admitted roundoff gap for ray parity.
        if joins and index in joins and _right(joins[index],p):
            interior=not interior
    return 1 if interior else -1


def check_rings(rings, tolerance):
    """Validate simple loops, including native bulges, before creating a HATCH."""
    if sum(map(len,rings))>4096:
        raise ValueError("Hatch boundary exceeds topology edge budget")
    sides=[]
    owners=[]
    boxes=[]
    for k,ring in enumerate(rings):
        pts=[xy(v) for v in ring]
        for i,v in enumerate(ring):
            e=bulged(pts[i],pts[(i+1)%len(pts)],v[2])
            owners.append((k,i))
            sides.append(e)
            if e.center is None:
                a,b=e.a,e.b
                boxes.append((min(a.real,b.real),min(a.imag,b.imag),
                              max(a.real,b.real),max(a.imag,b.imag)))
            else:
                if not e.epsilon<=tolerance/4:
                    raise ValueError("Insufficient coordinate resolution for hatch arc")
                boxes.append(e.box())
    for left,right in candidate_pairs(boxes,tolerance):
        k,i=owners[left]
        l,j=owners[right]
        e,f=sides[left],sides[right]
        if k==l and abs(i-j) in (1,len(rings[k])-1):
            if e.center is None and f.center is None:
                a,b=e.b-e.a,f.b-f.a
                if cross(a,b)==0 and dot(a,b)<0:
                    raise ValueError("Hatch retraces adjacent edge")
                continue
            shared=e.b if (i+1)%len(rings[k])==j else e.a
            overlap,points=contacts(e,f)
            if overlap or any(abs(p-shared)>max(e.epsilon,f.epsilon) for p in points):
                raise ValueError("Hatch adjacent edges intersect again")
            continue
        overlap,points=contacts(e,f)
        if overlap or points or _near(e,f,tolerance):
            raise ValueError("Hatch self-intersection" if k==l else "Hatch rings intersect or touch")
    # Once all loops are simple and disjoint a single interior witness suffices
    # for containment relative to the outer loop. Islands can have islands.
    if len(rings)>1:
        outer=sides[:len(rings[0])]
        for ring in rings[1:]:
            if _point_location(outer,range(len(outer)),xy(ring[0]),tolerance)!=1:
                raise ValueError("Hatch islands must be inside the exterior")


def _envelope(a,b):
    return min(a.real,b.real),min(a.imag,b.imag),max(a.real,b.real),max(a.imag,b.imag)


def _band_limits(e,tol):
    """Superset of the flanks and end caps of a segment/arc's tolerance tube.

    Between two successive events both point-in-material and distance > tol
    are constant predicates. Extra cuts from complete circles do no harm.
    """
    if e.center is None:
        off=1j*(e.b-e.a)*(tol/e.length)
        yield Edge(e.a+off,e.b+off)
        yield Edge(e.a-off,e.b-off)
    else:
        for r in (e.radius+tol,e.radius-tol):
            if r>0:
                yield Edge(e.center+r,e.center+r,e.center,r,math.tau)
        if abs(e.turn)==math.tau:
            return
    for p in (e.a,e.b):
        yield Edge(p+tol,p+tol,p,tol,math.tau)


def _position(edge,p):
    if edge.center is None:
        return dot(p-edge.a,(edge.b-edge.a)/edge.length)
    angle=phase(p-edge.center)-phase(edge.a-edge.center)
    return ((angle if edge.turn>0 else -angle)%math.tau)*edge.radius


def _sample(edge,fraction):
    if edge.center is None:
        return edge.a+(edge.b-edge.a)*fraction
    return edge.center+(edge.a-edge.center)*unit(edge.turn*fraction)


def _arc_samples(line,cuts):
    cuts.sort()
    for s,t in zip(cuts,cuts[1:]):
        if t>s:
            yield _sample(line,(s+t)*.5/line.length)


class Boundary:
    """Material outline or hollow curves in the XY plane, never plot pattern strokes."""
    solid=False

    def __init__(self, entity, precision):
        self.precision=precision
        self.curves=[]
        self._joins={}
        self.approximation=0.
        enabled=None
        if entity.dxftype()=="HATCH":
            enabled={id(p) for p in entity.paths.rendering_paths(entity.dxf.hatch_style)}
        try:
            for trace in paths(entity,Budget(65536),precision):
                if enabled is not None:
                    if id(entity.paths[trace.loop]) not in enabled:
                        continue
                    for i,e in enumerate(trace.edges):
                        prev=trace.edges[i-1]
                        if abs(e.a-prev.b)>max(e.epsilon,prev.epsilon):
                            raise ValueError("Hatch boundary is not closed")
                        if e.a!=prev.b:
                            # A parity correction belongs to this loop only.
                            # It is never a stroke, a contact or an overlap.
                            self._joins[len(self.curves)+i]=Edge(prev.b,e.a)
                self.curves.extend(trace.edges)
                self.approximation=max(self.approximation,trace.approximation)
        except Limit as exc:
            raise ValueError("Planar boundary query exceeded its subdivision budget") from exc
        if not self.curves or any(e.length<=e.epsilon for e in self.curves):
            raise ValueError("Empty or degenerate boundary")
        boxes=[e.box() for e in self.curves]
        for i,join in self._joins.items():
            boxes[i]=union((boxes[i],_envelope(join.a,join.b)))
        self.extent=union(boxes)
        self.index=BoxIndex(boxes)

    def _locate(self,p,tol,probe=None):
        x,y=p.real,p.imag
        if x>self.extent[2]+tol:
            return -1
        indices=self.index.query((x,y,self.extent[2],y),tol)
        return _point_location(self.curves,indices,p,tol,self._joins,probe)

    def _inside(self,p,tol):
        return self._locate(p,tol)==1

    def contains(self,point,tol):
        return self.solid and self._inside(xy(point),tol)

    def on_edge(self,point,tol):
        p=xy(point)
        return any(_within(self.curves[i],p,tol) for i in self.index.query(_envelope(p,p),tol))

    def hits(self,first,last,tol,witness=None):
        return self.hits_curve(Edge(xy(first),xy(last)),tol,witness)

    def hits_curve(self,line,tol,witness=None):
        a,b=line.a,line.b
        length=line.length
        if not length:
            return self.solid and self._inside(a,tol)
        if self.solid and (self._inside(a,tol) or self._inside(b,tol)):
            return True
        segment=SegmentCuts(line) if self.solid and line.center is None else None
        cuts=[0.,length]
        box=line.box() if line.center is not None else _envelope(a,b)
        for i in self.index.query(box,tol):
            e=self.curves[i]
            if segment is not None:
                if segment.add(e):
                    return True
                continue
            overlap,points=contacts(line,e)
            if overlap:
                return True
            for p in points:
                position=_position(line,p)
                if not 0<position<length:
                    continue
                if not self.solid:
                    eps=max(e.epsilon,line.epsilon)
                    if (eps<position<length-eps and
                            (witness is None or abs(p-xy(witness))>tol)):
                        return True
                else:
                    cuts.append(position)
        if not self.solid:
            return False
        uncertain=False
        samples=segment.samples() if segment is not None else _arc_samples(line,cuts)
        for point in samples:
            state=self._locate(point,tol,segment)
            if state==1:
                return True
            uncertain |= state==0
        if uncertain and tol>0:
            # A hole or notch may graze the midpoint only. Splitting at actual
            # boundary crossings alone is insufficient for a nonzero tolerance.
            for i in self.index.query(box,tol):
                for bound in _band_limits(self.curves[i],tol):
                    if segment is not None:
                        segment.add(bound)
                        continue
                    _,ps=contacts(line,bound)
                    for p in ps:
                        position=_position(line,p)
                        if 0<position<length:
                            cuts.append(position)
            samples=segment.samples() if segment is not None else _arc_samples(line,cuts)
            return any(self._locate(point,tol,segment)==1 for point in samples)
        return False

    def encloses_box(self,box,tol):
        """Corner tests alone miss a re-entrant wall crossing the label."""
        a,b=box
        corners=(a,Vec2(a.x,b.y),b,Vec2(b.x,a.y),a)
        if not all(self.contains(p,tol) or self.on_edge(p,tol) for p in corners[:-1]):
            return False
        if a.x>=b.x or a.y>=b.y or not self.contains((a+b)*.5,tol):
            return False
        # A concave entrance changes parity between successive intersections.
        for c,d in zip(corners,corners[1:]):
            side=Edge(xy(c),xy(d))
            step=(side.b-side.a)/side.length
            cuts=[0.,side.length]
            for i in self.index.query(side.box(),tol):
                _,ps=contacts(side,self.curves[i])
                cuts.extend(dot(p-side.a,step) for p in ps)
            cuts.sort()
            for x,y in zip(cuts,cuts[1:]):
                if y-x>tol:
                    point=side.a+step*((x+y)*.5)
                    if not self._inside(point,tol) and not self.on_edge((point.real,point.imag),tol):
                        return False
        # A complete void may miss every side and the centre. A simple
        # material boundary entering the open box has void on one side,
        # regardless of winding or nesting depth. Keep the side tolerance.
        return not any(_enters_box(self.curves[i],a,b,tol)
                       for i in self.index.query(_envelope(xy(a),xy(b)),tol))

    def hits_box(self,box,tol):
        a,b=box
        corners=(a,Vec2(a.x,b.y),b,Vec2(b.x,a.y),a)
        if any(self.hits(c,d,tol) for c,d in zip(corners,corners[1:])):
            return True
        # The box may contain a complete outline, or may itself lie in material.
        for i in self.index.query(_envelope(xy(a),xy(b)),tol):
            e=self.curves[i]
            if _enters_box(e,a,b,tol):
                return True
        return self.contains((a+b)*.5,tol)

    @property
    def edges(self):
        """Rendering compatibility only. Collision tests never call this."""
        result=[]
        for e in self.curves:
            a,b=Vec2(e.a.real,e.a.imag),Vec2(e.b.real,e.b.imag)
            if e.center is None:
                result.append((a,b))
                continue
            step=4*math.asin(math.sqrt(min(.5,self.precision/(2*e.radius))))
            if not step or len(result)+abs(e.turn)/step>65536:
                raise ValueError("Too many display chords")
            count=max(2,math.ceil(abs(e.turn)/step))
            angle=phase(e.a-e.center)
            for j in range(1,count+1):
                p=e.center+e.radius*unit(angle+e.turn*j/count)
                nxt=b if j==count else Vec2(p.real,p.imag)
                result.append((a,nxt))
                a=nxt
        return result


class HatchRegion(Boundary):
    """An even-odd filled region, including closed, declared process nodes."""
    solid=True


def curved(entity):
    return entity.dxftype() in {"ARC","CIRCLE"} or (
        entity.dxftype()=="LWPOLYLINE" and entity.has_arc)


def _enters_box(edge,a,b,tol):
    """Test open rectangle membership between exact boundary events.

    A full circle may touch both sides at its arbitrary start and midpoint.
    Its seam must not change the result.
    """
    x,y=a.x+tol,a.y+tol
    r,t=b.x-tol,b.y-tol
    if r<=x or t<=y:
        return False

    def inside(p):
        return x<p.real<r and y<p.imag<t

    if inside(edge.a) or inside(edge.b):
        return True
    box=(complex(x,y),complex(r,y),complex(r,t),complex(x,t),complex(x,y))
    cuts=[0.,edge.length]
    for start,end in zip(box,box[1:]):
        _,points=contacts(edge,Edge(start,end))
        cuts.extend(_position(edge,p) for p in points)
    cuts.sort()
    return any(inside(_sample(edge,(s+u)*.5/edge.length))
               for s,u in zip(cuts,cuts[1:]) if s<u)
