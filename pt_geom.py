"""Polygon Trim - the pure geometry. Standard library only, no adsk.

Everything Fusion-independent lives here so it can be tested outside Fusion
(tests/test_geom.py, run with py -3.10) and runs unchanged in Fusion's Python.

Conventions
    The outline lives in a plane fixed when the first node is placed: origin O and a
    right-handed frame (u, v, n), n pointing at the viewer. 2D points are (x, y) in
    that frame, 3D points are (x, y, z) tuples in model centimetres. The cutting tool
    is the outline swept along n between two depths z0 < z1 (a prism).
"""

import math

EPS = 1e-12


# --------------------------------------------------------------------------- #
# 3D vectors
# --------------------------------------------------------------------------- #

def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a):
    return math.sqrt(dot(a, a))


def unit(a):
    ln = norm(a)
    if ln < EPS:
        raise ValueError('zero vector')
    return (a[0] / ln, a[1] / ln, a[2] / ln)


# --------------------------------------------------------------------------- #
# the sketch plane
# --------------------------------------------------------------------------- #

def plane_frame(forward, up):
    """(u, v, n) from the camera: u to the right, v up, n towards the viewer."""
    f = unit(forward)
    right = cross(f, up)
    if norm(right) < 1e-9:                      # up parallel to the view: pick any
        right = cross(f, (1.0, 0.0, 0.0) if abs(f[0]) < 0.9 else (0.0, 1.0, 0.0))
    u = unit(right)
    v = unit(cross(u, f))
    return u, v, scale(f, -1.0)


def to2d(p, frame):
    o, u, v, n = frame
    d = sub(p, o)
    return (dot(d, u), dot(d, v))


def depth(p, frame):
    o, u, v, n = frame
    return dot(sub(p, o), n)


def to3d(q, frame, z=0.0):
    o, u, v, n = frame
    return (o[0] + q[0] * u[0] + q[1] * v[0] + z * n[0],
            o[1] + q[0] * u[1] + q[1] * v[1] + z * n[1],
            o[2] + q[0] * u[2] + q[1] * v[2] + z * n[2])


def ray_plane(origin, direction, frame, min_cos=0.02):
    """Where the ray meets the plane, in 2D. None when the view is edge-on to it:
    below min_cos a pixel of mouse travel is many centimetres in the plane."""
    o, u, v, n = frame
    dn = dot(direction, n)
    if abs(dn) < min_cos * norm(direction):
        return None
    t = dot(sub(o, origin), n) / dn
    return to2d(add(origin, scale(direction, t)), frame)


# --------------------------------------------------------------------------- #
# polygons
# --------------------------------------------------------------------------- #

def signed_area(poly):
    a = 0.0
    m = len(poly)
    for i in range(m):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % m]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _seg_cross(p1, p2, q1, q2):
    d1 = _orient(q1, q2, p1)
    d2 = _orient(q1, q2, p2)
    d3 = _orient(p1, p2, q1)
    d4 = _orient(p1, p2, q2)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return True
    return False


def is_simple(poly):
    """No two non-adjacent edges cross, and no zero-length edge."""
    m = len(poly)
    if m < 3:
        return False
    for i in range(m):
        a, b = poly[i], poly[(i + 1) % m]
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 1e-9:
            return False
    for i in range(m):
        a, b = poly[i], poly[(i + 1) % m]
        for j in range(i + 2, m):
            if i == 0 and j == m - 1:
                continue
            if _seg_cross(a, b, poly[j], poly[(j + 1) % m]):
                return False
    return abs(signed_area(poly)) > 1e-12


def point_in_polygon(x, y, poly):
    """Even-odd rule."""
    inside = False
    m = len(poly)
    xj, yj = poly[m - 1]
    for i in range(m):
        xi, yi = poly[i]
        if (yi > y) != (yj > y):
            if x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
        xj, yj = xi, yi
    return inside


def bbox2(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


# --------------------------------------------------------------------------- #
# rounded corners
# --------------------------------------------------------------------------- #

def fillet_outline(nodes, radius):
    """The outline as line and arc segments, counter-clockwise.

    Each corner is replaced by the arc tangent to both edges. Its set-back along
    each edge is r / tan(theta/2); it is capped at half of the shorter edge, so two
    neighbouring rounds can meet but never overlap, and the radius of that corner is
    reduced to match. Returns (segments, capped_corner_count).

    A segment is a dict:
        {'kind': 'line', 'p0', 'p1'}
        {'kind': 'arc',  'p0', 'p1', 'c', 'r', 'mid', 'convex', 'sweep'}
    """
    pts = [tuple(p) for p in nodes]
    if signed_area(pts) < 0:
        pts.reverse()
    m = len(pts)
    corners = []          # per corner: (T1, T2, arc or None)
    capped = 0
    for i in range(m):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % m]
        la = math.hypot(a[0] - b[0], a[1] - b[1])
        lc = math.hypot(c[0] - b[0], c[1] - b[1])
        if radius <= 0 or la < EPS or lc < EPS:
            corners.append((b, b, None))
            continue
        e1 = ((a[0] - b[0]) / la, (a[1] - b[1]) / la)
        e2 = ((c[0] - b[0]) / lc, (c[1] - b[1]) / lc)
        cosang = max(-1.0, min(1.0, e1[0] * e2[0] + e1[1] * e2[1]))
        theta = math.acos(cosang)                    # angle between the two edges
        if theta > math.pi - 1e-6 or theta < 1e-6:
            corners.append((b, b, None))             # straight through, or a spike
            continue
        t = radius / math.tan(theta / 2.0)
        r = radius
        tmax = 0.5 * min(la, lc)
        if t > tmax:
            t = tmax
            r = t * math.tan(theta / 2.0)
            capped += 1
        t1 = (b[0] + e1[0] * t, b[1] + e1[1] * t)
        t2 = (b[0] + e2[0] * t, b[1] + e2[1] * t)
        bis = (e1[0] + e2[0], e1[1] + e2[1])
        lb = math.hypot(bis[0], bis[1])
        dc = r / math.sin(theta / 2.0)
        cen = (b[0] + bis[0] / lb * dc, b[1] + bis[1] / lb * dc)
        convex = _orient(a, b, c) > 0                # left turn on a CCW outline
        hx, hy = (t1[0] + t2[0]) * 0.5 - cen[0], (t1[1] + t2[1]) * 0.5 - cen[1]
        lh = math.hypot(hx, hy)
        mid = (cen[0] + hx / lh * r, cen[1] + hy / lh * r)
        sweep = math.pi - theta
        corners.append((t1, t2, {'kind': 'arc', 'p0': t1, 'p1': t2, 'c': cen, 'r': r,
                                 'mid': mid, 'convex': convex,
                                 'sweep': sweep if convex else -sweep}))
    segs = []
    for i in range(m):
        t1, t2, arc = corners[i]
        if arc is not None:
            segs.append(arc)
        n1 = corners[(i + 1) % m][0]
        if math.hypot(n1[0] - t2[0], n1[1] - t2[1]) > 1e-9:
            segs.append({'kind': 'line', 'p0': t2, 'p1': n1})
    return segs, capped


def sample_outline(segs, step_deg=8.0):
    """The outline as a polygon (no repeated closing point)."""
    out = []
    for s in segs:
        out.append(s['p0'])
        if s['kind'] == 'arc':
            cx, cy = s['c']
            a0 = math.atan2(s['p0'][1] - cy, s['p0'][0] - cx)
            k = max(1, int(math.ceil(abs(math.degrees(s['sweep'])) / step_deg)))
            for j in range(1, k):
                a = a0 + s['sweep'] * j / k
                out.append((cx + s['r'] * math.cos(a), cy + s['r'] * math.sin(a)))
    return out


def outline_area(segs):
    """Exact enclosed area of a line/arc outline (shoelace + circular segments)."""
    a = 0.0
    for s in segs:
        x0, y0 = s['p0']
        x1, y1 = s['p1']
        a += 0.5 * (x0 * y1 - x1 * y0)
        if s['kind'] == 'arc':
            ang = s['sweep']
            a += 0.5 * s['r'] * s['r'] * (ang - math.sin(ang))
    return a


# --------------------------------------------------------------------------- #
# triangulation
# --------------------------------------------------------------------------- #

def ear_clip(poly):
    """Triangles (i, j, k) of a simple CCW polygon, all CCW."""
    idx = list(range(len(poly)))
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 10 * len(poly) * len(poly):
        guard += 1
        m = len(idx)
        found = False
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if _orient(a, b, c) <= 1e-18:
                continue
            ear = True
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                p = poly[j]
                if (_orient(a, b, p) >= 0 and _orient(b, c, p) >= 0
                        and _orient(c, a, p) >= 0):
                    ear = False
                    break
            if ear:
                tris.append((i0, i1, i2))
                del idx[k]
                found = True
                break
        if not found:
            break                        # degenerate leftovers: fan the rest
    for k in range(1, len(idx) - 1):
        tris.append((idx[0], idx[k], idx[k + 1]))
    return tris


# --------------------------------------------------------------------------- #
# the prism, as a mesh and as a B-Rep topology description
# --------------------------------------------------------------------------- #

def prism_mesh(outline, frame, z0, z1):
    """Closed, outward-oriented triangle mesh of the outline swept from z0 to z1.
    Returns (flat coords, flat triangle indices)."""
    poly = list(outline)
    if signed_area(poly) < 0:
        poly.reverse()
    m = len(poly)
    coords = []
    for z in (z0, z1):
        for q in poly:
            coords.extend(to3d(q, frame, z))
    tris = ear_clip(poly)
    idx = []
    for a, b, c in tris:
        idx.extend((m + a, m + b, m + c))              # top, normal +n
        idx.extend((c, b, a))                          # bottom, normal -n
    for i in range(m):
        j = (i + 1) % m
        idx.extend((i, j, m + j))
        idx.extend((i, m + j, m + i))
    return coords, idx


def prism_topology(segs, z0, z1):
    """Vertices, edges and faces of the prism over a line/arc outline.

    Pure description for BRepBodyDefinition, so that the topology can be tested:
        vertices : list of (x, y, z) in the plane frame (z = depth)
        edges    : dict name -> {'v0', 'v1', 'kind': 'line'|'arc', 'mid'(arc, xyz)}
        faces    : list of {'kind': 'plane'|'cylinder', ..., 'loop': [(edge, reversed)]}
    Loops run counter-clockwise seen from outside, so every face normal points out.
    """
    m = len(segs)
    verts = []
    for z in (z0, z1):
        for s in segs:
            verts.append((s['p0'][0], s['p0'][1], z))
    edges = {}
    for k, s in enumerate(segs):
        k1 = (k + 1) % m
        for tag, z, off in (('b', z0, 0), ('t', z1, m)):
            e = {'v0': off + k, 'v1': off + k1, 'kind': s['kind']}
            if s['kind'] == 'arc':
                e['mid'] = (s['mid'][0], s['mid'][1], z)
            edges['%s%d' % (tag, k)] = e
        edges['v%d' % k] = {'v0': k, 'v1': m + k, 'kind': 'line'}
    faces = []
    for k, s in enumerate(segs):
        k1 = (k + 1) % m
        loop = [('b%d' % k, False), ('v%d' % k1, False), ('t%d' % k, True), ('v%d' % k, True)]
        if s['kind'] == 'line':
            dx, dy = s['p1'][0] - s['p0'][0], s['p1'][1] - s['p0'][1]
            ln = math.hypot(dx, dy)
            faces.append({'kind': 'plane', 'point': (s['p0'][0], s['p0'][1], z0),
                          'normal': (dy / ln, -dx / ln, 0.0), 'loop': loop})
        else:
            faces.append({'kind': 'cylinder', 'centre': (s['c'][0], s['c'][1], z0),
                          'r': s['r'], 'reversed': not s['convex'], 'loop': loop})
    faces.append({'kind': 'plane', 'point': (0.0, 0.0, z1), 'normal': (0.0, 0.0, 1.0),
                  'loop': [('t%d' % k, False) for k in range(m)]})
    faces.append({'kind': 'plane', 'point': (0.0, 0.0, z0), 'normal': (0.0, 0.0, -1.0),
                  'loop': [('b%d' % k, True) for k in reversed(range(m))]})
    return verts, edges, faces


def faceted_segments(outline):
    """Line-only segments of a sampled outline (the fallback when arcs fail)."""
    poly = list(outline)
    if signed_area(poly) < 0:
        poly.reverse()
    m = len(poly)
    return [{'kind': 'line', 'p0': poly[i], 'p1': poly[(i + 1) % m]} for i in range(m)]


# --------------------------------------------------------------------------- #
# the fast preview: a display mesh clipped by the outline
# --------------------------------------------------------------------------- #

def split_convex(piece, a, b):
    """Split a convex polygon by the line through a, b: (left, right), either None."""
    left, right = [], []
    m = len(piece)
    sd = [_orient(a, b, p) for p in piece]
    for i in range(m):
        p, q = piece[i], piece[(i + 1) % m]
        sp, sq = sd[i], sd[(i + 1) % m]
        if sp >= 0:
            left.append(p)
        if sp <= 0:
            right.append(p)
        if (sp > 0 and sq < 0) or (sp < 0 and sq > 0):
            t = sp / (sp - sq)
            x = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
            left.append(x)
            right.append(x)
    return (left if len(left) >= 3 else None), (right if len(right) >= 3 else None)


def clip_triangle(tri, poly, segs_near):
    """Pieces of a 2D triangle inside and outside the polygon.

    Every polygon edge that can touch the triangle splits it along its whole line.
    The extra cuts past the edge's ends only make more pieces, but afterwards no
    piece is crossed by the outline, so its centroid decides it exactly.
    Returns (inside_pieces, outside_pieces), each a list of convex polygons.
    """
    pieces = [list(tri)]
    for a, b in segs_near:
        ex0, ex1 = min(a[0], b[0]), max(a[0], b[0])
        ey0, ey1 = min(a[1], b[1]), max(a[1], b[1])
        nxt = []
        for pc in pieces:
            x0, y0, x1, y1 = bbox2(pc)
            if x1 < ex0 or x0 > ex1 or y1 < ey0 or y0 > ey1:
                nxt.append(pc)
                continue
            l, r = split_convex(pc, a, b)
            if l is None or r is None:
                nxt.append(pc)
            else:
                nxt.append(l)
                nxt.append(r)
        pieces = nxt
    ins, outs = [], []
    for pc in pieces:
        cx = sum(p[0] for p in pc) / len(pc)
        cy = sum(p[1] for p in pc) / len(pc)
        (ins if point_in_polygon(cx, cy, poly) else outs).append(pc)
    return ins, outs


class Grid2D(object):
    """Uniform bucket grid of 2D points, for rectangle queries."""

    def __init__(self, xs, ys, per_cell=8):
        n = len(xs)
        self.x0, self.x1 = min(xs), max(xs)
        self.y0, self.y1 = min(ys), max(ys)
        w = max(self.x1 - self.x0, 1e-9)
        h = max(self.y1 - self.y0, 1e-9)
        cells = max(1, n // per_cell)
        self.cs = max(math.sqrt(w * h / cells), 1e-9)
        self.nx = int(w / self.cs) + 1
        self.ny = int(h / self.cs) + 1
        self.cells = {}
        for i in range(n):
            key = (int((xs[i] - self.x0) / self.cs), int((ys[i] - self.y0) / self.cs))
            self.cells.setdefault(key, []).append(i)

    def query(self, x0, y0, x1, y1):
        i0 = max(0, int((x0 - self.x0) / self.cs))
        i1 = min(self.nx - 1, int((x1 - self.x0) / self.cs))
        j0 = max(0, int((y0 - self.y0) / self.cs))
        j1 = min(self.ny - 1, int((y1 - self.y0) / self.cs))
        out = []
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                c = self.cells.get((i, j))
                if c:
                    out.extend(c)
        return out


def _seg_set(poly):
    m = len(poly)
    return set((tuple(poly[i]), tuple(poly[(i + 1) % m])) for i in range(m))


class MeshClip(object):
    """A triangle mesh classified against the outline, updated incrementally.

    The vertices are projected into the plane once. When the outline changes, only
    the vertices inside the bounding box of the segments that changed (old and new)
    can change side, so only those are re-tested: dragging one node of a 50k-vertex
    body re-tests a few hundred.

    Triangles larger than the vertex grid's cell (the few big triangles of a CAD
    face) can hold the whole outline with all three vertices outside it, so those
    are clipped whenever they overlap the outline, whatever their vertices say.
    Known limit (the exact B-Rep preview covers it): a SMALL triangle whose three
    vertices are on one side is taken whole, even if a sharp outline corner pokes
    into it.
    """

    def __init__(self, coords, idx, frame):
        self.coords = coords
        self.idx = idx
        nv = len(coords) // 3
        self.nv, self.nt = nv, len(idx) // 3
        o, u, v, n = frame
        xs, ys, zs = [0.0] * nv, [0.0] * nv, [0.0] * nv
        for i in range(nv):
            dx = coords[3 * i] - o[0]
            dy = coords[3 * i + 1] - o[1]
            dz = coords[3 * i + 2] - o[2]
            xs[i] = dx * u[0] + dy * u[1] + dz * u[2]
            ys[i] = dx * v[0] + dy * v[1] + dz * v[2]
            zs[i] = dx * n[0] + dy * n[1] + dz * n[2]
        self.xs, self.ys = xs, ys
        self.zmin, self.zmax = min(zs), max(zs)
        self.grid = Grid2D(xs, ys)
        adj = [[] for _ in range(nv)]
        for t in range(self.nt):
            adj[idx[3 * t]].append(t)
            adj[idx[3 * t + 1]].append(t)
            adj[idx[3 * t + 2]].append(t)
        self.adj = adj
        gr = self.grid                 # a tiny mesh has one cell: cap by its size too
        lim = min(2.0 * gr.cs, 0.05 * math.hypot(gr.x1 - gr.x0, gr.y1 - gr.y0))
        big = []
        for t in range(self.nt):
            a, b, c = idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]
            bx0, bx1 = min(xs[a], xs[b], xs[c]), max(xs[a], xs[b], xs[c])
            by0, by1 = min(ys[a], ys[b], ys[c]), max(ys[a], ys[b], ys[c])
            if bx1 - bx0 > lim or by1 - by0 > lim:
                big.append((t, bx0, by0, bx1, by1))
        self.big = big
        self.flag = bytearray(nv)
        self.cnt = bytearray(self.nt)
        self.poly = None

    def _test(self, verts, poly):
        x0, y0, x1, y1 = bbox2(poly)
        xs, ys, flag, cnt, adj = self.xs, self.ys, self.flag, self.cnt, self.adj
        changed = 0
        for i in verts:
            x, y = xs[i], ys[i]
            f = 1 if (x0 <= x <= x1 and y0 <= y <= y1 and point_in_polygon(x, y, poly)) else 0
            if f != flag[i]:
                flag[i] = f
                changed += 1
                d = 1 if f else -1
                for t in adj[i]:
                    cnt[t] += d
        return changed

    def set_outline(self, poly):
        """Re-classify. Returns the number of vertices that changed side."""
        poly = [tuple(p) for p in poly]
        if self.poly is None:
            x0, y0, x1, y1 = bbox2(poly)
            changed = self._test(self.grid.query(x0, y0, x1, y1), poly)
        else:
            old, new = _seg_set(self.poly), _seg_set(poly)
            diff = (old - new) | (new - old)
            if not diff:
                self.poly = poly
                return 0
            pts = [p for s in diff for p in s]
            x0, y0, x1, y1 = bbox2(pts)
            changed = self._test(self.grid.query(x0, y0, x1, y1), poly)
        self.poly = poly
        return changed

    def region(self, inside):
        """The part of the mesh on one side of the outline.

        Returns (whole, piece_coords, piece_idx): `whole` indexes triangles taken as
        they are (their vertex indices into the ORIGINAL coords, flat), and the
        boundary triangles come back cut, as new flat coords + indices.
        """
        idx, cnt, xs, ys, co = self.idx, self.cnt, self.xs, self.ys, self.coords
        full = 3 if inside else 0
        whole = []
        pc, pi = [], []
        poly = self.poly
        m = len(poly)
        seg_list = [(poly[i], poly[(i + 1) % m]) for i in range(m)]
        px0, py0, px1, py1 = bbox2(poly)
        force = set(t for t, bx0, by0, bx1, by1 in self.big
                    if not (bx1 < px0 or bx0 > px1 or by1 < py0 or by0 > py1))
        for t in range(self.nt):
            c = cnt[t]
            if t in force:
                pass
            elif c == full:
                whole.extend(idx[3 * t:3 * t + 3])
                continue
            elif c == 0 or c == 3:
                continue
            ia, ib, ic = idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]
            A, B, C = (xs[ia], ys[ia]), (xs[ib], ys[ib]), (xs[ic], ys[ic])
            det = (B[0] - A[0]) * (C[1] - A[1]) - (C[0] - A[0]) * (B[1] - A[1])
            if abs(det) < 1e-14:                       # seen edge-on: by centroid
                cx, cy = (A[0] + B[0] + C[0]) / 3.0, (A[1] + B[1] + C[1]) / 3.0
                if point_in_polygon(cx, cy, poly) == inside:
                    whole.extend((ia, ib, ic))
                continue
            tx0, ty0, tx1, ty1 = bbox2((A, B, C))
            near = [s for s in seg_list
                    if not (max(s[0][0], s[1][0]) < tx0 or min(s[0][0], s[1][0]) > tx1
                            or max(s[0][1], s[1][1]) < ty0 or min(s[0][1], s[1][1]) > ty1)]
            ins, outs = clip_triangle((A, B, C), poly, near)
            pa = co[3 * ia:3 * ia + 3]
            pb = co[3 * ib:3 * ib + 3]
            pcc = co[3 * ic:3 * ic + 3]
            for piece in (ins if inside else outs):
                base = len(pc) // 3
                for (x, y) in piece:
                    wb = ((x - A[0]) * (C[1] - A[1]) - (C[0] - A[0]) * (y - A[1])) / det
                    wc = ((B[0] - A[0]) * (y - A[1]) - (x - A[0]) * (B[1] - A[1])) / det
                    wa = 1.0 - wb - wc
                    pc.extend((wa * pa[0] + wb * pb[0] + wc * pcc[0],
                               wa * pa[1] + wb * pb[1] + wc * pcc[1],
                               wa * pa[2] + wb * pb[2] + wc * pcc[2]))
                for k in range(1, len(piece) - 1):
                    pi.extend((base, base + k, base + k + 1))
        return whole, pc, pi


def mesh_area(coords, idx):
    a = 0.0
    for t in range(len(idx) // 3):
        p = coords[3 * idx[3 * t]:3 * idx[3 * t] + 3]
        q = coords[3 * idx[3 * t + 1]:3 * idx[3 * t + 1] + 3]
        r = coords[3 * idx[3 * t + 2]:3 * idx[3 * t + 2] + 3]
        a += 0.5 * norm(cross(sub(q, p), sub(r, p)))
    return a


def mesh_volume(coords, idx):
    v = 0.0
    for t in range(len(idx) // 3):
        p = coords[3 * idx[3 * t]:3 * idx[3 * t] + 3]
        q = coords[3 * idx[3 * t + 1]:3 * idx[3 * t + 1] + 3]
        r = coords[3 * idx[3 * t + 2]:3 * idx[3 * t + 2] + 3]
        v += dot(p, cross(q, r)) / 6.0
    return v


# --------------------------------------------------------------------------- #
# picking nodes and edges on screen
# --------------------------------------------------------------------------- #

def nearest_node(screen_pts, x, y, tol_px):
    """Index of the nearest screen point within tol_px, else None."""
    best, bd = None, tol_px * tol_px
    for i, p in enumerate(screen_pts):
        if p is None:
            continue
        d = (p[0] - x) ** 2 + (p[1] - y) ** 2
        if d <= bd:
            best, bd = i, d
    return best


def nearest_edge(screen_pts, x, y, tol_px):
    """(edge index i for edge i -> i+1, parameter t) of the nearest closed-polygon
    edge within tol_px, else None."""
    best, bd = None, tol_px * tol_px
    m = len(screen_pts)
    for i in range(m):
        a, b = screen_pts[i], screen_pts[(i + 1) % m]
        if a is None or b is None:
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / l2))
        px, py = a[0] + t * dx, a[1] + t * dy
        d = (px - x) ** 2 + (py - y) ** 2
        if d <= bd:
            best, bd = (i, t), d
    return best
