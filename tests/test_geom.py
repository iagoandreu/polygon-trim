"""Tests for pt_geom. Run:  py -3.10 tests/test_geom.py"""
import math
import os
import random
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pt_geom as g

IDENT = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1.0, abs(a), abs(b)), (a, b)


def test_frame():
    for f, up in (((0, 0, -1), (0, 1, 0)), ((1, 2, 3), (0, 0, 1)), ((0, 0, 1), (0, 0, 1))):
        u, v, n = g.plane_frame(f, up)
        for a in (u, v, n):
            close(g.norm(a), 1.0)
        close(g.dot(u, v), 0.0)
        close(g.dot(u, n), 0.0)
        c = g.cross(u, v)
        for i in range(3):
            close(c[i], n[i])
        fu = g.unit(f)
        for i in range(3):
            close(n[i], -fu[i])
    u, v, n = g.plane_frame((0, 0, -1), (0, 1, 0))
    assert u == (1.0, 0.0, 0.0) and v == (0.0, 1.0, 0.0), (u, v)


def test_ray_plane():
    fr = ((1.0, 2.0, 3.0),) + g.plane_frame((0.3, -0.2, -1.0), (0, 1, 0))
    q = (2.5, -1.25)
    p = g.to3d(q, fr, 0.0)
    eye = g.add(p, g.scale(fr[3], 7.0))
    d = g.sub(p, eye)
    r = g.ray_plane(eye, d, fr)
    close(r[0], q[0])
    close(r[1], q[1])
    assert g.ray_plane(eye, fr[1], fr) is None          # parallel to the plane


def test_simple_and_pip():
    sq = [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert g.is_simple(sq)
    assert not g.is_simple([(0, 0), (1, 1), (1, 0), (0, 1)])   # bow-tie
    assert not g.is_simple([(0, 0), (1, 0)])
    assert g.point_in_polygon(0.5, 0.5, sq)
    assert not g.point_in_polygon(1.5, 0.5, sq)


def test_fillet_square():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    segs, capped = g.fillet_outline(sq, 2.0)
    assert capped == 0
    assert [s['kind'] for s in segs].count('arc') == 4
    close(g.outline_area(segs), 100 - (16 - 4 * math.pi))
    poly = g.sample_outline(segs, 1.0)
    close(g.signed_area(poly), 100 - (16 - 4 * math.pi), 1e-3)
    for s in segs:                                    # tangent continuity
        if s['kind'] == 'arc':
            for p in (s['p0'], s['p1']):
                close(math.hypot(p[0] - s['c'][0], p[1] - s['c'][1]), s['r'])
    segs0, _ = g.fillet_outline(sq, 0.0)
    assert all(s['kind'] == 'line' for s in segs0) and len(segs0) == 4
    close(g.outline_area(segs0), 100.0)
    # clockwise input comes out counter-clockwise
    segs_cw, _ = g.fillet_outline(list(reversed(sq)), 2.0)
    close(g.outline_area(segs_cw), 100 - (16 - 4 * math.pi))


def test_fillet_concave():
    L = [(0, 0), (10, 0), (10, 5), (5, 5), (5, 10), (0, 10)]
    segs, capped = g.fillet_outline(L, 1.0)
    assert capped == 0
    arcs = [s for s in segs if s['kind'] == 'arc']
    assert sum(1 for a in arcs if not a['convex']) == 1
    close(g.outline_area(segs), 75 - 4 * (1 - math.pi / 4))
    close(g.signed_area(g.sample_outline(segs, 0.5)), 75 - 4 * (1 - math.pi / 4), 1e-4)


def test_fillet_capped():
    tri = [(0, 0), (1, 0), (0.5, 0.8)]
    segs, capped = g.fillet_outline(tri, 5.0)
    assert capped == 3
    assert [s['kind'] for s in segs].count('arc') == 3
    eq, _ = g.fillet_outline([(0, 0), (1, 0), (0.5, math.sqrt(0.75))], 5.0)
    assert all(s['kind'] == 'arc' for s in eq)       # equilateral: rounds meet mid-edge
    close(g.outline_area(eq), math.pi * (0.5 / math.sqrt(3)) ** 2)   # the incircle
    for i, s in enumerate(segs):
        nx = segs[(i + 1) % len(segs)]
        close(s['p1'][0], nx['p0'][0])
        close(s['p1'][1], nx['p0'][1])
    assert 0 < g.outline_area(segs) < g.signed_area(tri)


def _star(k=7, r0=1.0, r1=2.5, seed=1):
    rnd = random.Random(seed)
    pts = []
    for i in range(2 * k):
        a = math.pi * i / k
        r = (r1 if i % 2 else r0) * (0.8 + 0.4 * rnd.random())
        pts.append((r * math.cos(a), r * math.sin(a)))
    return pts


def test_ear_clip():
    for seed in range(5):
        p = _star(seed=seed)
        tris = g.ear_clip(p)
        assert len(tris) == len(p) - 2
        a = sum(g.signed_area([p[i], p[j], p[k]]) for i, j, k in tris)
        close(a, g.signed_area(p), 1e-9)
        assert all(g.signed_area([p[i], p[j], p[k]]) > 0 for i, j, k in tris)


def _closed(idx):
    de = Counter()
    for t in range(len(idx) // 3):
        a, b, c = idx[3 * t:3 * t + 3]
        for e in ((a, b), (b, c), (c, a)):
            de[e] += 1
    return all(de[(b, a)] == n for (a, b), n in de.items())


def test_prism_mesh():
    fr = ((1.0, -2.0, 0.5),) + g.plane_frame((0.2, 0.5, -1.0), (0, 1, 0))
    segs, _ = g.fillet_outline(_star(seed=3), 0.2)
    poly = g.sample_outline(segs, 5.0)
    co, idx = g.prism_mesh(poly, fr, -1.5, 2.0)
    assert _closed(idx)
    close(g.mesh_volume(co, idx), g.signed_area(poly) * 3.5, 1e-9)
    co2, idx2 = g.prism_mesh(list(reversed(poly)), fr, -1.5, 2.0)
    close(g.mesh_volume(co2, idx2), g.signed_area(poly) * 3.5, 1e-9)


def test_prism_topology():
    for r in (0.0, 0.3, 50.0):
        segs, _ = g.fillet_outline([(0, 0), (4, 0), (4, 2), (2, 2), (2, 4), (0, 4)], r)
        V, E, F = g.prism_topology(segs, -1.0, 1.0)
        assert len(V) - len(E) + len(F) == 2
        use = Counter()
        for f in F:
            loop = f['loop']
            for i, (e, rev) in enumerate(loop):
                use[(e, rev)] += 1
                ed = E[e]
                end = ed['v0'] if rev else ed['v1']
                e2, rev2 = loop[(i + 1) % len(loop)]
                start2 = E[e2]['v1'] if rev2 else E[e2]['v0']
                assert end == start2, (f['kind'], e, e2)
        for e in E:
            assert use[(e, False)] == 1 and use[(e, True)] == 1, e
        # every planar side face normal points away from the outline centroid side
        for f in F:
            if f['kind'] == 'plane' and f['normal'][2] == 0:
                p, n = f['point'], f['normal']
                probe = (p[0] + 1e-3 * n[0], p[1] + 1e-3 * n[1])
                # a point just outside the face (mid-edge) must be outside the outline
                e = E[f['loop'][0][0]]
                a, b = V[e['v0']], V[e['v1']]
                mid = ((a[0] + b[0]) / 2 + 1e-3 * n[0], (a[1] + b[1]) / 2 + 1e-3 * n[1])
                assert not g.point_in_polygon(mid[0], mid[1], g.sample_outline(segs, 2.0))


def _grid_mesh(n, size=10.0, z=lambda x, y: 0.0):
    co, idx = [], []
    h = size / n
    for j in range(n + 1):
        for i in range(n + 1):
            x, y = -size / 2 + i * h, -size / 2 + j * h
            co.extend((x, y, z(x, y)))
    for j in range(n):
        for i in range(n):
            a = j * (n + 1) + i
            idx.extend((a, a + 1, a + n + 2, a, a + n + 2, a + n + 1))
    return co, idx


def _region_area(mc, inside):
    whole, pc, pi = mc.region(inside)
    return g.mesh_area(mc.coords, whole) + g.mesh_area(pc, pi)


def test_meshclip_exact_on_flat():
    co, idx = _grid_mesh(40)
    mc = g.MeshClip(co, idx, IDENT)
    poly = g.sample_outline(g.fillet_outline([(-3.1, -2.2), (3.3, -1.7), (0.4, 3.9)], 0.8)[0], 4)
    mc.set_outline(poly)
    a_in = _region_area(mc, True)
    a_out = _region_area(mc, False)
    close(a_in, g.signed_area(poly), 1e-9)
    close(a_in + a_out, 100.0, 1e-9)


def test_meshclip_big_triangles():
    # a CAD face: two triangles, the outline wholly inside one of them
    co = [-10.0, -10.0, 0.0, 10.0, -10.0, 0.0, 10.0, 10.0, 0.0, -10.0, 10.0, 0.0]
    idx = [0, 1, 2, 0, 2, 3]
    mc = g.MeshClip(co, idx, IDENT)
    poly = [(2.0, -6.0), (6.0, -6.0), (6.0, -2.0)]
    mc.set_outline(poly)
    close(_region_area(mc, True), g.signed_area(poly), 1e-9)
    close(_region_area(mc, False), 400.0 - g.signed_area(poly), 1e-9)
    poly = [(-2.0, -2.0), (2.0, -2.0), (2.0, 2.0), (-2.0, 2.0)]   # across the diagonal
    mc.set_outline(poly)
    close(_region_area(mc, True), 16.0, 1e-9)


def test_meshclip_incremental_matches_fresh():
    co, idx = _grid_mesh(60, z=lambda x, y: 0.3 * math.sin(x) * math.cos(y))
    fr = ((0.0, 0.0, 0.0),) + g.plane_frame((0.1, -0.2, -1.0), (0, 1, 0))
    nodes = [(-3.0, -3.0), (3.0, -2.5), (3.5, 3.0), (-2.0, 3.2)]
    mc = g.MeshClip(co, idx, fr)
    mc.set_outline(g.sample_outline(g.fillet_outline(nodes, 0.5)[0]))
    rnd = random.Random(7)
    for step in range(25):
        k = rnd.randrange(len(nodes))
        nodes[k] = (nodes[k][0] + rnd.uniform(-0.6, 0.6), nodes[k][1] + rnd.uniform(-0.6, 0.6))
        if not g.is_simple(nodes):
            continue
        poly = g.sample_outline(g.fillet_outline(nodes, 0.5)[0])
        mc.set_outline(poly)
        fresh = g.MeshClip(co, idx, fr)
        fresh.set_outline(poly)
        assert mc.flag == fresh.flag and mc.cnt == fresh.cnt, step
    close(_region_area(mc, True) + _region_area(mc, False), g.mesh_area(co, idx), 1e-9)


def test_meshclip_speed():
    co, idx = _grid_mesh(316)                       # ~100k vertices, 200k triangles
    t0 = time.time()
    mc = g.MeshClip(co, idx, IDENT)
    t_build = time.time() - t0
    nodes = [(-2.0, -2.0), (2.0, -2.0), (2.0, 2.0), (-2.0, 2.0)]
    mc.set_outline(nodes)
    t0 = time.time()
    for k in range(10):
        nodes[2] = (2.0 + 0.05 * k, 2.0 + 0.03 * k)
        mc.set_outline(nodes)
    t_drag = (time.time() - t0) / 10
    t0 = time.time()
    mc.region(True)
    t_reg = time.time() - t0
    print('  100k verts: build %.2f s, drag update %.1f ms, region %.1f ms'
          % (t_build, t_drag * 1000, t_reg * 1000))
    assert t_drag < 0.05


def test_pick():
    pts = [(0, 0), (100, 0), (100, 100), (0, 100)]
    assert g.nearest_node(pts, 3, 4, 6) == 0
    assert g.nearest_node(pts, 50, 50, 6) is None
    e = g.nearest_edge(pts, 50, 3, 6)
    assert e[0] == 0 and abs(e[1] - 0.5) < 1e-9
    assert g.nearest_edge(pts, 50, 50, 6) is None


if __name__ == '__main__':
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print('ok   %s' % name)
            except Exception:
                fails += 1
                import traceback
                print('FAIL %s' % name)
                traceback.print_exc()
    print('%d failed' % fails)
    sys.exit(1 if fails else 0)
