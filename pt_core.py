"""Polygon Trim - all the working code. Re-imported on every command event and every
dev job, so editing this file takes effect on the next click; only PolygonTrim.py
needs a Stop/Run.

NOTHING MAY LIVE IN A MODULE GLOBAL BETWEEN EVENTS: importlib.reload resets them.
Per-invocation state lives in the _pt_state module (see state()), never reloaded.

HOW IT WORKS
    0. By default only chosen bodies are trimmed: bodies selected before opening the
       command are taken, otherwise the dialog starts in picking mode. While the
       command runs, the target bodies are shown at 80 % opacity (restored on OK or
       Cancel) so the red preview reads through them. Fusion rolls model changes
       back on every preview, opacity included, so it is re-applied in executePreview.
    1. Clicks place nodes on a plane through the first clicked point, facing the
       view at that moment, like a sketch polyline: hovering the first node (3+
       nodes) enlarges it, and clicking it closes the outline (Enter also closes);
       Backspace removes the last node.
    2. Closed, the outline is a prism through every target along the plane normal.
       Nodes can be dragged from any view; they move in their plane. A node under
       the cursor is enlarged (the cursor itself is left alone). Ctrl+click on
       an edge inserts a node, Shift+click on a node deletes it.
    3. While dragging, the part that will go is drawn red and semi-transparent: each
       body's tessellation, cut by the outline (pt_geom.MeshClip, incremental).
       On release, B-Rep bodies get the exact result of a temporary boolean.
    4. OK applies it as features: one base feature with the prism per component,
       then Combine (cut / intersect) or a copy + both, and the prism is removed.

UNITS: Fusion is centimetres everywhere; the dialog shows millimetres.
"""

import adsk.core
import adsk.fusion

import importlib
import json
import math
import os
import sys
import time
import traceback
import types

ADDIN_DIR = os.path.dirname(os.path.realpath(__file__))
if ADDIN_DIR not in sys.path:
    sys.path.insert(0, ADDIN_DIR)
import pt_geom as G
importlib.reload(G)

MM = 0.1
CMD_ID = 'PolygonTrim_Trim'
CMD_NAME = 'Polygon Trim'
RES_DIR = os.path.join(ADDIN_DIR, 'resources', 'PolygonTrim')
# Nodes are drawn as screen-facing, pixel-sized disc meshes, not point images:
# Fusion scales a point image 2x on a 200 % display and it comes out blurred and
# octagonal; a mesh is rasterised at the native resolution.
# Radii are logical pixels. Fusion brightens custom-graphics colours (input
# (0, 30, 132) shows as (0, 110, 220), the Bone Curve blue; 255 white shows as 239).
NODE_BLUE = (0, 30, 132)
NODE_WHITE = (255, 255, 255)
NODE_PLAIN = ((5.5, NODE_BLUE), (3.5, NODE_WHITE))   # white disc, blue ring
NODE_HOT = ((7.5, NODE_WHITE), (6.0, NODE_BLUE))     # bigger, blue, white ring
_DISC_N = 40
TARGET_OPACITY = 0.8         # target bodies while the command runs
SETTINGS_PATH = os.path.join(ADDIN_DIR, 'last_trim.json')
LOG_PATH = os.path.join(ADDIN_DIR, 'PolygonTrim.log')

MODE_IN = 'Remove inside'
MODE_OUT = 'Remove outside'
MODE_BOTH = 'Keep both (split)'
MODES = [MODE_IN, MODE_OUT, MODE_BOTH]

DEFAULTS = {'mode': MODE_IN, 'only_sel': True, 'fillet': False, 'radius': 1.0,
            'keep_orig': False, 'exact': True}

PANEL_GROUPS = [
    ['SolidModifyPanel'],
    ['ParaMeshModifyPanel'],
    ['SolidCreatePanel', 'MakePanel'],
]

PICK_PX = 10.0               # node / edge grab distance on screen
DRAG_FRAME_S = 0.04          # at most one preview rebuild per 40 ms while dragging
MESH_TOL_CM = 0.01           # tessellation of B-Rep targets for the fast preview
ARC_STEP_DEG = 6.0
RED = (230, 30, 30)
RED_OPACITY = 0.45
OUTLINE_RGB = (255, 200, 0)
BAD_RGB = (255, 60, 200)


def log(msg):
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as fh:
            fh.write('%s  %s\n' % (time.strftime('%H:%M:%S'), msg))
    except Exception:
        pass


def short_error(tb):
    return tb.strip().splitlines()[-1]


# --------------------------------------------------------------------------- #
# state
# --------------------------------------------------------------------------- #

def state():
    st = sys.modules.get('_pt_state')
    if st is None:
        st = types.ModuleType('_pt_state')
        st.session = None
        st.handlers = []
        st.command = None
        st.mouse_seen = {}
        sys.modules['_pt_state'] = st
    return st


def new_session(app):
    st = state()
    clear_graphics(app)
    st.session = {
        'phase': 'draw',        # 'draw' while placing nodes, 'edit' once closed
        'frame': None,          # (O, u, v, n), fixed by the first click
        'nodes': [],            # 2D, in the order the user placed them
        'cursor': None,         # 2D rubber-band end while drawing
        'drag': None,           # {'i', 'z', 'off'} while a node is held
        'hot': None,            # index of the node under the cursor (drawn bigger)
        'picking': False,       # the body selection input is active
        'faded': {},            # key -> (native body, its own opacity) while faded
        'targets': {},          # key -> dict, built when the outline closes
        'picked': [],           # bodies for "only these bodies", kept OUT of the selection
        'segs': None, 'poly': None, 'capped': 0, 'simple': True,
        'z0': None, 'z1': None,
        'exact': {},            # key -> temporary BRepBody of what goes
        'exact_stale': True,
        'last_frame': 0.0,
        'stats': {},
        'error': None,
    }
    st.mouse_seen = {'down': 0, 'drag': 0, 'move': 0, 'up': 0, 'key': 0}
    return st.session


def session():
    return state().session


def load_settings():
    opts = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding='utf-8') as fh:
            saved = json.load(fh)
        for k in DEFAULTS:
            if k in saved:
                opts[k] = saved[k]
    except Exception:
        pass
    if opts['mode'] not in MODES:
        opts['mode'] = MODE_IN
    return opts


def save_settings(opts):
    try:
        with open(SETTINGS_PATH, 'w', encoding='utf-8') as fh:
            json.dump({k: opts[k] for k in DEFAULTS}, fh, indent=2)
    except Exception:
        pass


def read_opts(inputs):
    o = dict(DEFAULTS)
    dd = inputs.itemById('mode')
    if dd and dd.selectedItem:
        o['mode'] = dd.selectedItem.name
    for k in ('fillet', 'keep_orig', 'exact', 'only_sel'):
        i = inputs.itemById(k)
        o[k] = bool(i.value) if i else False
    r = inputs.itemById('radius')
    o['radius'] = (r.value / MM) if r else DEFAULTS['radius']
    return o


# --------------------------------------------------------------------------- #
# bodies
# --------------------------------------------------------------------------- #

def body_key(body):
    try:
        return body.entityToken
    except Exception:
        return '%s|%s' % (body.name, id(body))


def is_mesh(body):
    try:
        return body.objectType == adsk.fusion.MeshBody.classType()
    except Exception:
        return False


def visible_bodies(app):
    """Visible solids and meshes, as assembly-context proxies."""
    design = adsk.fusion.Design.cast(app.activeProduct)
    if not design:
        return []
    root = design.rootComponent
    out = []

    def take(coll):
        for b in coll:
            try:
                if b.isVisible and (is_mesh(b) or b.isSolid):
                    out.append(b)
            except Exception:
                pass

    take(root.bRepBodies)
    take(root.meshBodies)
    for occ in root.allOccurrences:
        if occ.isVisible:
            take(occ.bRepBodies)
            take(occ.meshBodies)
    return out


def tessellate(body):
    """(flat coords, flat indices) in assembly cm for any body."""
    if is_mesh(body):
        tm = body.displayMesh
    else:
        calc = body.meshManager.createMeshCalculator()
        calc.surfaceTolerance = MESH_TOL_CM
        tm = calc.calculate()
    return list(tm.nodeCoordinatesAsDouble), list(tm.nodeIndices)


def world_matrix(body):
    """Occurrence transform of a proxy (identity for a root body)."""
    try:
        occ = body.assemblyContext
    except Exception:
        occ = None
    return occ.transform2 if occ else adsk.core.Matrix3D.create()


def native(body):
    try:
        nb = body.nativeObject
        return nb if nb else body
    except Exception:
        return body


def world_copy(body):
    """Temporary copy of a B-Rep body in assembly space."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    nb = native(body)
    c = tbm.copy(nb)
    if nb is not body:
        tbm.transform(c, world_matrix(body))
    return c


def fade_targets(s, opts):
    """Show the bodies that will be trimmed at TARGET_OPACITY, restore the rest.
    Only the body's own opacity override is touched, and put back as it was."""
    if opts['only_sel']:
        bodies = list(s['picked'])
    else:
        bodies = [t['body'] for t in s['targets'].values()]
    want = {}
    for b in bodies:
        nb = native(b)
        want[body_key(nb)] = nb
    for k in [k for k in s['faded'] if k not in want]:
        _unfade_one(s, k)
    for k, nb in want.items():
        if k in s['faded']:
            continue
        try:
            own = nb.opacity
            s['faded'][k] = (nb, own)
            nb.opacity = min(own, TARGET_OPACITY)
        except Exception:
            log('fade %s: %s' % (getattr(nb, 'name', '?'), traceback.format_exc()))


def _unfade_one(s, k):
    nb, own = s['faded'].pop(k)
    try:
        if nb.isValid:
            nb.opacity = own
    except Exception:
        log('unfade: %s' % traceback.format_exc())


def refade(s):
    """Put the fade back after Fusion's preview rollback reset it."""
    for nb, own in s['faded'].values():
        try:
            if nb.isValid and abs(nb.opacity - min(own, TARGET_OPACITY)) > 1e-3:
                nb.opacity = min(own, TARGET_OPACITY)
        except Exception:
            log('refade: %s' % traceback.format_exc())


def unfade_all(s):
    for k in list(s['faded']):
        _unfade_one(s, k)


def build_targets(app, s, inputs):
    opts = read_opts(inputs)
    bodies = list(s['picked']) if opts['only_sel'] else visible_bodies(app)
    s['targets'] = {}
    t0 = time.time()
    for b in bodies:
        try:
            if not is_mesh(b) and not b.isSolid:
                continue
            co, idx = tessellate(b)
            if not idx:
                continue
            s['targets'][body_key(b)] = {'body': b, 'name': b.name, 'mesh': is_mesh(b),
                                         'clip': G.MeshClip(co, idx, s['frame'])}
        except Exception:
            log('tessellate %s: %s' % (getattr(b, 'name', '?'), traceback.format_exc()))
    if s['targets']:
        zmin = min(t['clip'].zmin for t in s['targets'].values())
        zmax = max(t['clip'].zmax for t in s['targets'].values())
        pad = 0.1 + 0.02 * (zmax - zmin)
        s['z0'], s['z1'] = zmin - pad, zmax + pad
    s['stats']['tessellate_s'] = round(time.time() - t0, 3)


# --------------------------------------------------------------------------- #
# the outline
# --------------------------------------------------------------------------- #

def update_outline(s, opts):
    """Recompute the rounded outline from the nodes. Returns True when usable."""
    nodes = s['nodes']
    if len(nodes) < 3:
        s['segs'] = s['poly'] = None
        s['simple'] = False
        return False
    r = opts['radius'] * MM if opts['fillet'] else 0.0
    s['simple'] = G.is_simple(nodes)
    segs, capped = G.fillet_outline(nodes, r)
    s['segs'], s['capped'] = segs, capped
    s['poly'] = G.sample_outline(segs, ARC_STEP_DEG)
    return s['simple']


def reclassify(s):
    t0 = time.time()
    for t in s['targets'].values():
        t['clip'].set_outline(s['poly'])
    s['stats']['classify_ms'] = round((time.time() - t0) * 1000, 1)
    s['exact_stale'] = True


# --------------------------------------------------------------------------- #
# the prism as a B-Rep
# --------------------------------------------------------------------------- #

def _p3(xyz, frame):
    return adsk.core.Point3D.create(*G.to3d((xyz[0], xyz[1]), frame, xyz[2]))


def _v3(vec2z, frame):
    o, u, v, n = frame
    x, y, z = vec2z
    return adsk.core.Vector3D.create(x * u[0] + y * v[0] + z * n[0],
                                     x * u[1] + y * v[1] + z * n[1],
                                     x * u[2] + y * v[2] + z * n[2])


def _prism_from_segs(segs, frame, z0, z1):
    verts, edges, faces = G.prism_topology(segs, z0, z1)
    bd = adsk.fusion.BRepBodyDefinition.create()
    bd.doFullHealing = True
    shell = bd.lumpDefinitions.add().shellDefinitions.add()
    vd = [bd.createVertexDefinition(_p3(p, frame)) for p in verts]
    ed = {}
    for name, e in edges.items():
        p0, p1 = _p3(verts[e['v0']], frame), _p3(verts[e['v1']], frame)
        if e['kind'] == 'arc':
            curve = adsk.core.Arc3D.createByThreePoints(p0, _p3(e['mid'], frame), p1)
        else:
            curve = adsk.core.Line3D.create(p0, p1)
        ed[name] = bd.createEdgeDefinitionByCurve(vd[e['v0']], vd[e['v1']], curve)
    n_axis = _v3((0.0, 0.0, 1.0), frame)
    for f in faces:
        if f['kind'] == 'plane':
            surf = adsk.core.Plane.create(_p3(f['point'], frame), _v3(f['normal'], frame))
            rev = False
        else:
            surf = adsk.core.Cylinder.create(_p3(f['centre'], frame), n_axis, f['r'])
            rev = f['reversed']
        fd = shell.faceDefinitions.add(surf, rev)
        loop = fd.loopDefinitions.add()
        for name, r in f['loop']:
            loop.bRepCoEdgeDefinitions.add(ed[name], r)
    body = bd.createBody()
    return body, list(bd.outcomeInfo or [])


def make_prism(s):
    """The cutting prism as a temporary body, checked by volume. Arcs first; if that
    body fails or its volume is off, the same outline faceted (planes only)."""
    frame, z0, z1 = s['frame'], s['z0'], s['z1']
    want = G.outline_area(s['segs']) * (z1 - z0)
    tries = [('arcs', s['segs'])]
    if any(x['kind'] == 'arc' for x in s['segs']):
        tries.append(('faceted', G.faceted_segments(s['poly'])))
    for label, segs in tries:
        try:
            body, info = _prism_from_segs(segs, frame, z0, z1)
            if body and body.isSolid:
                vol = body.volume
                if label == 'faceted':
                    want = abs(G.signed_area(s['poly'])) * (z1 - z0)
                if abs(vol - want) <= 1e-3 * want:
                    s['stats']['prism'] = label
                    return body
                log('prism %s: volume %.6g, expected %.6g' % (label, vol, want))
            else:
                log('prism %s: not solid %s' % (label, info))
        except Exception:
            log('prism %s: %s' % (label, traceback.format_exc()))
    s['error'] = 'Could not build the cutting prism (see PolygonTrim.log).'
    return None


def exact_preview(s, opts):
    """What goes, exactly, for every touched B-Rep target."""
    s['exact'] = {}
    s['exact_stale'] = False
    if not s['simple'] or s['poly'] is None:
        return
    t0 = time.time()
    prism = make_prism(s)
    if prism is None:
        return
    tbm = adsk.fusion.TemporaryBRepManager.get()
    BT = adsk.fusion.BooleanTypes
    keep_out = opts['mode'] == MODE_OUT
    for key, t in s['targets'].items():
        if t['mesh'] or not touched(t, opts['mode']):
            continue
        try:
            body = world_copy(t['body'])
            op = BT.DifferenceBooleanType if keep_out else BT.IntersectionBooleanType
            tbm.booleanOperation(body, tbm.copy(prism), op)
            s['exact'][key] = body
        except Exception:
            log('exact %s: %s' % (t['name'], traceback.format_exc()))
    s['stats']['exact_ms'] = round((time.time() - t0) * 1000, 1)


def touched(t, mode):
    """Does the outline change this body at all (from the vertex classification)?"""
    clip = t['clip']
    n_in = sum(clip.flag)
    if mode == MODE_OUT:
        return n_in < clip.nv
    return n_in > 0


# --------------------------------------------------------------------------- #
# graphics
# --------------------------------------------------------------------------- #

def graphics_root(app):
    design = adsk.fusion.Design.cast(app.activeProduct)
    return design.rootComponent.customGraphicsGroups if design else None


def clear_graphics(app):
    try:
        cg = graphics_root(app)
        if cg:
            for i in range(cg.count - 1, -1, -1):
                g = cg.item(i)
                if g.id.startswith('PolygonTrim'):
                    g.deleteMe()
    except Exception:
        pass


def _group(app, gid):
    cg = graphics_root(app)
    for i in range(cg.count):
        g = cg.item(i)
        if g.id == gid:
            g.deleteMe()
            break
    g = cg.add()
    g.id = gid
    return g


def _colour(entity, rgb, opacity=None):
    entity.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
        adsk.core.Color.create(rgb[0], rgb[1], rgb[2], 255))
    if opacity is not None:
        entity.setOpacity(opacity, True)
    return entity


def _red_material():
    c = adsk.core.Color.create(RED[0], RED[1], RED[2], 255)
    dark = adsk.core.Color.create(RED[0] // 3, RED[1] // 3, RED[2] // 3, 255)
    return adsk.fusion.CustomGraphicsBasicMaterialColorEffect.create(
        c, dark, dark, dark, 0.0, RED_OPACITY)


def draw_preview(app, s, opts):
    """The red region: exact bodies where they exist, clipped tessellation elsewhere."""
    g = _group(app, 'PolygonTrim_preview')
    if s['phase'] != 'edit' or not s['simple'] or s['poly'] is None:
        return
    inside = opts['mode'] != MODE_OUT
    mat = _red_material()
    t0 = time.time()
    for key, t in s['targets'].items():
        if key in s['exact'] and not s['exact_stale']:
            try:
                # drawn as its tessellation: a custom B-Rep body ignores depthPriority
                # and z-fights with the faces it shares with the target
                if 'exact_mesh' not in t or t['exact_mesh'][0] is not s['exact'][key]:
                    t['exact_mesh'] = (s['exact'][key],) + tessellate(s['exact'][key])
                _, co, ix = t['exact_mesh']
                e = g.addMesh(adsk.fusion.CustomGraphicsCoordinates.create(co), ix, [], [])
                e.color = mat
                e.depthPriority = 1
                continue
            except Exception:
                log('addBRepBody: %s' % traceback.format_exc())
        clip = t['clip']
        whole, pc, pi = clip.region(inside)
        if whole:
            if 'gfx_coords' not in t:
                t['gfx_coords'] = clip.coords
            m = g.addMesh(adsk.fusion.CustomGraphicsCoordinates.create(t['gfx_coords']),
                          whole, [], [])
            m.color = mat
            m.depthPriority = 1
        if pi:
            m = g.addMesh(adsk.fusion.CustomGraphicsCoordinates.create(pc), pi, [], [])
            m.color = mat
            m.depthPriority = 1
    s['stats']['draw_ms'] = round((time.time() - t0) * 1000, 1)


def _strip(g, pts3, rgb, closed, weight=2.0, pattern=None):
    flat = []
    for p in pts3:
        flat.extend(p)
    if closed and pts3:
        flat.extend(pts3[0])
    n = len(flat) // 3
    if n < 2:
        return None
    ln = g.addLines(adsk.fusion.CustomGraphicsCoordinates.create(flat), list(range(n)), True)
    _colour(ln, rgb)
    ln.weight = weight
    ln.depthPriority = 2
    if pattern is not None:
        ln.lineStylePattern = pattern
        ln.isScreenSpaceLineStyle = True
    return ln


def draw_outline(app, s):
    g = _group(app, 'PolygonTrim_outline')
    fr = s['frame']
    if fr is None or not s['nodes']:
        return
    rgb = OUTLINE_RGB if (s['phase'] == 'draw' or s['simple']) else BAD_RGB
    nodes = s['nodes']
    if s['phase'] == 'draw':
        pts = [G.to3d(q, fr, 0.0) for q in nodes]
        if s['cursor'] is not None:
            pts.append(G.to3d(s['cursor'], fr, 0.0))
        _strip(g, pts, rgb, False)
        if s['cursor'] is not None and len(nodes) >= 2:
            _strip(g, [pts[-1], pts[0]], rgb, False, 1.0,
                   adsk.fusion.LineStylePatterns.dashedLineStylePattern)
        levels = [0.0]
    else:
        poly = s['poly'] if s['poly'] else nodes
        levels = [s['z0'], 0.0, s['z1']]
        for z in levels:
            _strip(g, [G.to3d(q, fr, z) for q in poly], rgb, True, 2.0 if z == 0.0 else 1.0)
        flat = []
        for q in nodes:
            flat.extend(G.to3d(q, fr, s['z0']))
            flat.extend(G.to3d(q, fr, s['z1']))
        ln = g.addLines(adsk.fusion.CustomGraphicsCoordinates.create(flat),
                        list(range(len(flat) // 3)), False)
        _colour(ln, rgb)
        ln.weight = 1.0
        if s['segs'] and any(x['kind'] == 'arc' for x in s['segs']):
            _strip(g, [G.to3d(q, fr, 0.0) for q in nodes], rgb, True, 1.0,
                   adsk.fusion.LineStylePatterns.dashedLineStylePattern)
    hot = s['drag']['i'] if s['drag'] else s['hot']
    plain, big = [], []
    for z in levels:
        for i, q in enumerate(nodes):
            (big if i == hot else plain).extend(G.to3d(q, fr, z))
    try:
        for flat, style, pri in ((plain, NODE_PLAIN, 3), (big, NODE_HOT, 5)):
            for k in range(0, len(flat), 3):
                for j, (r, rgb) in enumerate(style):
                    _disc(g, flat[k:k + 3], r, rgb, pri + j)
    except Exception:
        log('node discs: %s' % traceback.format_exc())


def _disc(g, centre, r_px, rgb, priority):
    """A filled disc of r_px logical pixels at a model point, facing the screen."""
    c = [0.0, 0.0, 0.0]
    idx = []
    for k in range(_DISC_N):
        a = 2.0 * math.pi * k / _DISC_N
        c += [r_px * math.cos(a), r_px * math.sin(a), 0.0]
        idx += [0, 1 + k, 1 + (k + 1) % _DISC_N]
    m = g.addMesh(adsk.fusion.CustomGraphicsCoordinates.create(c), idx, [], [])
    _colour(m, rgb)
    tr = adsk.core.Matrix3D.create()
    tr.translation = adsk.core.Vector3D.create(centre[0], centre[1], centre[2])
    m.transform = tr
    m.billBoarding = adsk.fusion.CustomGraphicsBillBoard.create(None)
    m.viewScale = adsk.fusion.CustomGraphicsViewScale.create(
        1.0, adsk.core.Point3D.create(0.0, 0.0, 0.0))
    m.depthPriority = priority
    return m


def redraw(app, s, opts):
    try:
        draw_preview(app, s, opts)
    except Exception:
        log('draw_preview: %s' % traceback.format_exc())
    try:
        draw_outline(app, s)
    except Exception:
        log('draw_outline: %s' % traceback.format_exc())
    try:
        app.activeViewport.refresh()
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# viewport rays
# --------------------------------------------------------------------------- #

def ray_from_view(vp, pt2d):
    """(origin, direction) in model cm through a viewport point. Both the
    perspective and the orthographic ray are built; the one that reprojects onto the
    cursor wins (see Fit Primitives' notes: cameraType cannot be trusted)."""
    p = vp.viewToModelSpace(pt2d)
    cam = vp.camera
    eye, tgt = cam.eye, cam.target
    f = G.unit((tgt.x - eye.x, tgt.y - eye.y, tgt.z - eye.z))
    focal = max(eye.distanceTo(tgt), 1.0)
    along = G.dot((p.x - eye.x, p.y - eye.y, p.z - eye.z), f)
    back = along + focal
    ortho_o = (p.x - f[0] * back, p.y - f[1] * back, p.z - f[2] * back)
    cands = []
    to_p = (p.x - eye.x, p.y - eye.y, p.z - eye.z)
    if G.norm(to_p) > 1e-9:
        if G.dot(to_p, f) < 0:
            to_p = G.scale(to_p, -1.0)
        cands.append(((eye.x, eye.y, eye.z), G.unit(to_p)))
    cands.append((ortho_o, f))
    sc = focal * 0.1
    best, err = None, None
    for o, d in cands:
        back_pt = vp.modelToViewSpace(adsk.core.Point3D.create(*G.add(o, G.scale(d, sc))))
        if back_pt is None:
            continue
        e = math.hypot(back_pt.x - pt2d.x, back_pt.y - pt2d.y)
        if err is None or e < err:
            best, err = (o, d), e
    return best if best else ((eye.x, eye.y, eye.z), f)


def first_hit(app, origin, direction):
    """Nearest point where the ray meets a visible body, or None."""
    design = adsk.fusion.Design.cast(app.activeProduct)
    root = design.rootComponent
    o = adsk.core.Point3D.create(*origin)
    d = adsk.core.Vector3D.create(*direction)
    best = None
    try:
        hits = adsk.core.ObjectCollection.create()
        ents = root.findBRepUsingRay(o, d, adsk.fusion.BRepEntityTypes.BRepFaceEntityType,
                                     -1, True, hits)
        for i in range(ents.count if ents else 0):
            p = hits.item(i)
            dist = o.distanceTo(p)
            if best is None or dist < best[0]:
                best = (dist, (p.x, p.y, p.z))
    except Exception:
        pass
    for b in visible_bodies(app):
        if not is_mesh(b):
            continue
        try:
            for p in b.calculateCollisionsWithRay(o, d):
                dist = o.distanceTo(p)
                if best is None or dist < best[0]:
                    best = (dist, (p.x, p.y, p.z))
                break
        except Exception:
            pass
    return best[1] if best else None


def start_frame(app, vp, pt2d):
    """Fix the sketch plane: facing the current view, through the first point hit."""
    origin, d = ray_from_view(vp, pt2d)
    cam = vp.camera
    up = (cam.upVector.x, cam.upVector.y, cam.upVector.z)
    u, v, n = G.plane_frame((cam.target.x - cam.eye.x, cam.target.y - cam.eye.y,
                             cam.target.z - cam.eye.z), up)
    hit = first_hit(app, origin, d)
    if hit is None:
        hit = (cam.target.x, cam.target.y, cam.target.z)
    return (hit, u, v, n)


def screen(vp, p3):
    q = vp.modelToViewSpace(adsk.core.Point3D.create(*p3))
    return (q.x, q.y) if q is not None else None


# --------------------------------------------------------------------------- #
# interaction
# --------------------------------------------------------------------------- #

def _close_outline(app, s, inputs):
    if len(s['nodes']) < 3:
        return False
    opts = read_opts(inputs)
    s['phase'] = 'edit'
    s['cursor'] = None
    build_targets(app, s, inputs)
    fade_targets(s, opts)
    if update_outline(s, opts):
        reclassify(s)
        if opts['exact']:
            exact_preview(s, opts)
    _refresh_info(inputs, s)
    return True


def grab(s, vp, x, y):
    """Which node's prism edge is under the cursor, and at what depth."""
    fr = s['frame']
    best = None
    for i, q in enumerate(s['nodes']):
        a = screen(vp, G.to3d(q, fr, s['z0']))
        b = screen(vp, G.to3d(q, fr, s['z1']))
        if a is None or b is None:
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 < 1e-9 else max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / l2))
        d = math.hypot(a[0] + t * dx - x, a[1] + t * dy - y)
        if d <= PICK_PX and (best is None or d < best[0]):
            best = (d, i, s['z0'] + t * (s['z1'] - s['z0']))
    return (best[1], best[2]) if best else None


def _set_hot(app, s, vp, hot):
    """Enlarge the hovered node. The cursor is not changed (user preference)."""
    if hot != s['hot']:
        s['hot'] = hot
        draw_outline(app, s)
        vp.refresh()


def _near_first(s, vp, x, y):
    if len(s['nodes']) < 3:
        return False
    p0 = screen(vp, G.to3d(s['nodes'][0], s['frame'], 0.0))
    return bool(p0) and math.hypot(p0[0] - x, p0[1] - y) <= PICK_PX


def _plane_at(fr, z):
    o, u, v, n = fr
    return (G.add(o, G.scale(n, z)), u, v, n)


def on_mouse(args, phase):
    try:
        st = state()
        st.mouse_seen[phase] = st.mouse_seen.get(phase, 0) + 1
        s = st.session
        cmd = st.command
        if s is None or cmd is None:
            return
        inputs = cmd.commandInputs
        vp = args.viewport
        pt = args.viewportPosition
        if pt is None or vp is None:
            return
        handle_mouse(adsk.core.Application.get(), s, inputs, vp, pt, phase,
                     args.button, args.keyboardModifiers)
    except Exception:
        log(traceback.format_exc())


def handle_mouse(app, s, inputs, vp, pt, phase, button, mods):
    """All mouse logic, callable from the dev bridge with a synthetic point."""
    left = bool(button & adsk.core.MouseButtons.LeftMouseButton) if button is not None else False
    shift = bool(mods & adsk.core.KeyboardModifiers.ShiftKeyboardModifier)
    ctrl = bool(mods & adsk.core.KeyboardModifiers.CtrlKeyboardModifier)
    opts = read_opts(inputs)
    sel = inputs.itemById('bodies')
    if sel is not None and sel.isVisible:
        return                                 # picking bodies, not drawing

    if s['phase'] == 'draw':
        if phase == 'down' and left:
            if s['frame'] is None:
                s['frame'] = start_frame(app, vp, pt)
            o, d = ray_from_view(vp, pt)
            q = G.ray_plane(o, d, s['frame'])
            if q is None:
                return
            if _near_first(s, vp, pt.x, pt.y):
                s['hot'] = None
                _close_outline(app, s, inputs)
                redraw(app, s, read_opts(inputs))
                return
            s['nodes'].append(q)
            _refresh_info(inputs, s)
            redraw(app, s, opts)
        elif phase == 'move' and s['frame'] is not None and s['nodes']:
            now = time.time()
            if now - s['last_frame'] < DRAG_FRAME_S:
                return
            s['last_frame'] = now
            o, d = ray_from_view(vp, pt)
            q = G.ray_plane(o, d, s['frame'])
            if q is not None:
                s['cursor'] = q
                s['hot'] = 0 if _near_first(s, vp, pt.x, pt.y) else None
                draw_outline(app, s)
                vp.refresh()
        return

    # edit phase
    if phase == 'down' and left:
        g = grab(s, vp, pt.x, pt.y)
        if g is not None and shift:
            if len(s['nodes']) > 3:
                del s['nodes'][g[0]]
                _after_edit(app, s, inputs, opts, final=True)
            return
        if g is None and ctrl:
            sp = [screen(vp, G.to3d(q, s['frame'], 0.0)) for q in s['nodes']]
            e = G.nearest_edge(sp, pt.x, pt.y, PICK_PX)
            if e is not None:
                i, t = e
                a, b = s['nodes'][i], s['nodes'][(i + 1) % len(s['nodes'])]
                s['nodes'].insert(i + 1, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
                _after_edit(app, s, inputs, opts, final=True)
            return
        if g is not None:
            i, z = g
            o, d = ray_from_view(vp, pt)
            q = G.ray_plane(o, d, _plane_at(s['frame'], z))
            if q is None:
                return
            node = s['nodes'][i]
            s['drag'] = {'i': i, 'z': z, 'off': (node[0] - q[0], node[1] - q[1])}
    elif phase in ('drag', 'move') and s['drag'] is not None:
        now = time.time()
        if now - s['last_frame'] < DRAG_FRAME_S:
            return
        s['last_frame'] = now
        dr = s['drag']
        o, d = ray_from_view(vp, pt)
        q = G.ray_plane(o, d, _plane_at(s['frame'], dr['z']))
        if q is None:
            return
        s['nodes'][dr['i']] = (q[0] + dr['off'][0], q[1] + dr['off'][1])
        _after_edit(app, s, inputs, opts, final=False)
    elif phase == 'up' and s['drag'] is not None:
        s['drag'] = None
        _after_edit(app, s, inputs, opts, final=True)
    elif phase == 'move' and s['drag'] is None:
        g = grab(s, vp, pt.x, pt.y)
        _set_hot(app, s, vp, g[0] if g else None)


def _after_edit(app, s, inputs, opts, final):
    ok = update_outline(s, opts)
    if ok:
        reclassify(s)
    if final:
        if ok and opts['exact']:
            exact_preview(s, opts)
        _refresh_info(inputs, s)          # wipes the graphics: draw after it
    redraw(app, s, opts)


def on_key(args):
    try:
        st = state()
        st.mouse_seen['key'] = st.mouse_seen.get('key', 0) + 1
        s, cmd = st.session, st.command
        if s is None or cmd is None:
            return
        handle_key(adsk.core.Application.get(), s, cmd.commandInputs, args.keyCode)
    except Exception:
        log(traceback.format_exc())


def handle_key(app, s, inputs, code):
    K = adsk.core.KeyCodes
    if s['phase'] != 'draw':
        return
    if code in (K.EnterKeyCode, K.ReturnKeyCode):
        if _close_outline(app, s, inputs):
            redraw(app, s, read_opts(inputs))
    elif code == K.BackspaceKeyCode and s['nodes']:
        s['nodes'].pop()
        if not s['nodes']:
            s['frame'] = None
        _refresh_info(inputs, s)
        redraw(app, s, read_opts(inputs))


# --------------------------------------------------------------------------- #
# dialog
# --------------------------------------------------------------------------- #

def report(s, opts=None):
    if s['phase'] == 'draw':
        n = len(s['nodes'])
        if s['picking']:
            return '<b>Pick the bodies to trim</b>, then <b>Done choosing</b>.'
        if n == 0:
            return ('Click on the view to place nodes (at least 3). The outline is '
                    'drawn on a plane facing the view at the first click.')
        if n < 3:
            return '%d node%s.' % (n, '' if n == 1 else 's')
        return '%d nodes. Click the first node (or Enter) to close the outline.' % n
    lines = []
    if s.get('error'):
        lines.append('<b>%s</b>' % s['error'])
    if not s['simple']:
        lines.append('<b>The outline crosses itself.</b> Move a node back.')
    nt = len(s['targets'])
    lines.append('%d node%s, %d bod%s in reach.' % (len(s['nodes']), '' if len(s['nodes']) == 1 else 's',
                                                     nt, 'y' if nt == 1 else 'ies'))
    if s['capped']:
        lines.append('%d corner%s rounded smaller than the radius (short edges).'
                     % (s['capped'], '' if s['capped'] == 1 else 's'))
    return '<br>'.join(lines)


def _refresh_info(inputs, s):
    box = inputs.itemById('info')
    if box:
        box.formattedText = report(s)
    pk = inputs.itemById('picked_info')
    if pk:
        pk.formattedText = '%d bod%s chosen' % (len(s['picked']), 'y' if len(s['picked']) == 1 else 'ies')


def on_created(app, cmd):
    s = new_session(app)
    opts = load_settings()
    ui = app.userInterface
    pre = []
    try:
        for i in range(ui.activeSelections.count):
            e = ui.activeSelections.item(i).entity
            if isinstance(e, (adsk.fusion.BRepBody, adsk.fusion.MeshBody)):
                pre.append(e)
    except Exception:
        pass
    s['picked'] = pre
    try:
        ui.activeSelections.clear()       # the highlight would hide the red preview
    except Exception:
        pass

    inputs = cmd.commandInputs
    cmd.setDialogInitialSize(380, 420)
    cmd.isExecutedWhenPreEmpted = False
    cmd.okButtonText = 'Trim'

    dd = inputs.addDropDownCommandInput('mode', 'Operation',
                                        adsk.core.DropDownStyles.TextListDropDownStyle)
    for m in MODES:
        dd.listItems.add(m, m == opts['mode'])

    only = inputs.addBoolValueInput('only_sel', 'Only chosen bodies', True, '', opts['only_sel'])
    only.tooltip = ('Off: every visible solid and mesh body under the outline is trimmed.\n'
                    'On: only the bodies you choose. Bodies selected before opening the '
                    'command are taken as chosen.')
    sel = inputs.addSelectionInput('bodies', 'Bodies', 'Pick the bodies to trim, then Done')
    sel.addSelectionFilter('SolidBodies')
    sel.addSelectionFilter('MeshBodies')
    sel.setSelectionLimits(0, 0)
    sel.isVisible = False
    inputs.addBoolValueInput('pick', 'Choose bodies', False, '', False).isVisible = False
    inputs.addBoolValueInput('pick_done', 'Done choosing', False, '', False).isVisible = False
    inputs.addTextBoxCommandInput('picked_info', '', '', 1, True).isVisible = False

    inputs.addBoolValueInput('fillet', 'Round corners', True, '', opts['fillet'])
    r = inputs.addValueInput('radius', 'Radius', 'mm',
                             adsk.core.ValueInput.createByReal(opts['radius'] * MM))
    r.isEnabled = opts['fillet']
    inputs.addBoolValueInput('keep_orig', 'Keep original (hidden copy)', True, '',
                             opts['keep_orig'])
    ex = inputs.addBoolValueInput('exact', 'Exact preview on release', True, '', opts['exact'])
    ex.tooltip = ('After each drag, solid bodies show the exact boolean result. '
                  'Off keeps only the fast tessellated preview.')
    inputs.addBoolValueInput('restart', 'Start over', False, '', False)
    inputs.addTextBoxCommandInput('info', '', report(s), 3, True)
    inputs.addTextBoxCommandInput('controls', 'Controls', CONTROLS, 6, True)

    _wire(app, cmd)
    if opts['only_sel']:
        s['picking'] = not pre
        _set_picking(inputs, not pre)
    fade_targets(s, opts)
    _refresh_info(inputs, s)


CONTROLS = ('<b>Click</b>: place a node<br>'
            '<b>Click the first node</b> or <b>Enter</b>: close the outline<br>'
            '<b>Backspace</b>: remove the last node<br>'
            '<b>Drag a node</b>: move it (from any view)<br>'
            '<b>Ctrl+click an edge</b>: insert a node<br>'
            '<b>Shift+click a node</b>: delete it (min. 3)')


def _wire(app, cmd):
    st = state()
    st.handlers = []
    st.command = cmd
    for h, ev in ((_MouseDown(), cmd.mouseDown), (_MouseDrag(), cmd.mouseDrag),
                  (_MouseUp(), cmd.mouseUp), (_MouseMove(), cmd.mouseMove),
                  (_KeyDown(), cmd.keyDown), (_Destroy(), cmd.destroy),
                  (_Preview(), cmd.executePreview)):
        ev.add(h)
        st.handlers.append(h)


class _MouseDown(adsk.core.MouseEventHandler):
    def notify(self, args):
        on_mouse(args, 'down')


class _MouseDrag(adsk.core.MouseEventHandler):
    def notify(self, args):
        on_mouse(args, 'drag')


class _MouseUp(adsk.core.MouseEventHandler):
    def notify(self, args):
        on_mouse(args, 'up')


class _MouseMove(adsk.core.MouseEventHandler):
    def notify(self, args):
        on_mouse(args, 'move')


class _KeyDown(adsk.core.KeyboardEventHandler):
    def notify(self, args):
        on_key(args)


class _Preview(adsk.core.CommandEventHandler):
    """Fusion aborts the preview after an input change, which can delete the custom
    graphics drawn since; redrawing here puts them back (the Operation dropdown
    left the view blank without it)."""
    def notify(self, args):
        try:
            s = session()
            if s is not None:
                s['stats']['previews'] = s['stats'].get('previews', 0) + 1
                refade(s)
                redraw(adsk.core.Application.get(), s, read_opts(args.command.commandInputs))
        except Exception:
            log(traceback.format_exc())


class _Destroy(adsk.core.CommandEventHandler):
    def notify(self, args):
        on_destroy(adsk.core.Application.get(), args.command)


def _set_picking(inputs, on):
    inputs.itemById('bodies').isVisible = on
    inputs.itemById('pick_done').isVisible = on
    inputs.itemById('pick').isVisible = not on and inputs.itemById('only_sel').value
    inputs.itemById('picked_info').isVisible = not on and inputs.itemById('only_sel').value


def on_input_changed(app, inputs, changed_id):
    """Every input write wipes the custom graphics, so this always ends in a redraw."""
    s = session()
    if s is None:
        return
    opts = read_opts(inputs)
    s['stats'].setdefault('changed', []).append(changed_id)
    if changed_id == 'only_sel':
        if opts['only_sel']:
            _set_picking(inputs, True)
            s['picking'] = True
            sel = inputs.itemById('bodies')
            for b in s['picked']:
                sel.addSelection(b)
        else:
            _set_picking(inputs, False)
            s['picking'] = False
        _rebuild_if_closed(app, s, inputs)
        fade_targets(s, read_opts(inputs))
    elif changed_id == 'pick':
        btn = inputs.itemById('pick')
        if btn.value:
            btn.value = False
            _set_picking(inputs, True)
            s['picking'] = True
            sel = inputs.itemById('bodies')
            for b in s['picked']:
                sel.addSelection(b)
    elif changed_id == 'pick_done':
        btn = inputs.itemById('pick_done')
        if btn.value:
            btn.value = False
            sel = inputs.itemById('bodies')
            s['picked'] = [sel.selection(i).entity for i in range(sel.selectionCount)]
            sel.clearSelection()
            _set_picking(inputs, False)
            s['picking'] = False
            _rebuild_if_closed(app, s, inputs)
            fade_targets(s, opts)
    elif changed_id == 'fillet':
        inputs.itemById('radius').isEnabled = opts['fillet']
        _after_edit_if_closed(app, s, inputs, opts)
    elif changed_id in ('radius', 'mode'):
        _after_edit_if_closed(app, s, inputs, opts)
    elif changed_id == 'exact':
        if opts['exact'] and s['phase'] == 'edit':
            exact_preview(s, opts)
        else:
            s['exact'] = {}
    elif changed_id == 'restart':
        btn = inputs.itemById('restart')
        if btn.value:
            btn.value = False
            keep = {k: s[k] for k in ('picked', 'faded', 'picking')}
            s = new_session(app)
            s.update(keep)
    _refresh_info(inputs, s)
    redraw(app, s, read_opts(inputs))


def _after_edit_if_closed(app, s, inputs, opts):
    if s['phase'] != 'edit':
        return
    if update_outline(s, opts):
        reclassify(s)
        if opts['exact']:
            exact_preview(s, opts)


def _rebuild_if_closed(app, s, inputs):
    if s['phase'] != 'edit':
        return
    opts = read_opts(inputs)
    build_targets(app, s, inputs)
    _after_edit_if_closed(app, s, inputs, opts)


def on_validate(inputs):
    s = session()
    return bool(s and s['phase'] == 'edit' and s['simple'] and s['targets']
                and not inputs.itemById('bodies').isVisible)


# --------------------------------------------------------------------------- #
# applying the trim
# --------------------------------------------------------------------------- #

def is_parametric(design):
    return design.designType == adsk.fusion.DesignTypes.ParametricDesignType


def _local(body, world_body):
    """A temporary body moved from assembly space into the body's component."""
    m = world_matrix(body).copy()
    if not m.invert():
        raise RuntimeError('occurrence transform not invertible')
    tbm = adsk.fusion.TemporaryBRepManager.get()
    c = tbm.copy(world_body)
    tbm.transform(c, m)
    return c


def _add_tool_brep(comp, temp, parametric):
    if parametric:
        bf = comp.features.baseFeatures.add()
        bf.startEdit()
        try:
            comp.bRepBodies.add(temp, bf)
        finally:
            bf.finishEdit()
        tool = bf.bodies.item(bf.bodies.count - 1)
    else:
        tool = comp.bRepBodies.add(temp)
    tool.name = 'Polygon Trim tool'
    return tool


def _add_tool_mesh(comp, coords, idx, parametric):
    if parametric:
        bf = comp.features.baseFeatures.add()
        bf.startEdit()
        try:
            mb = comp.meshBodies.addByTriangleMeshData(coords, idx, [], [])
        finally:
            bf.finishEdit()
        bodies = list(bf.meshBodies)
        mb = bodies[-1] if bodies else mb
    else:
        mb = comp.meshBodies.addByTriangleMeshData(coords, idx, [], [])
    mb.name = 'Polygon Trim tool'
    return mb


def _remove(comp, entity, parametric):
    if parametric and not is_mesh(entity):
        comp.features.removeFeatures.add(entity)
    else:
        entity.deleteMe()


def _copy_body(comp, body, name):
    if is_mesh(body):
        # copyPasteBodies raises InternalValidationError on a mesh body in a
        # parametric design: rebuild it from its own triangles (component space)
        tm = body.displayMesh           # TriangleMesh (.mesh is a PolygonMesh)
        des = adsk.fusion.Design.cast(comp.parentDesign)
        nb = _add_tool_mesh(comp, list(tm.nodeCoordinatesAsDouble), list(tm.nodeIndices),
                            is_parametric(des))
        nb.name = name
        return nb
    cp = comp.features.copyPasteBodies.add(body)
    try:
        nb = cp.bodies.item(0)
    except Exception:
        nb = None
    if nb is None:                                   # mesh bodies in a direct design
        nb = [b for b in (comp.meshBodies if is_mesh(body) else comp.bRepBodies)][-1]
    nb.name = name
    return nb


def classify_exact(t, prism):
    """('none' | 'all' | 'part') share of the body inside the prism, by volume."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    body = world_copy(t['body'])
    v = body.volume
    inter = tbm.copy(body)
    tbm.booleanOperation(inter, tbm.copy(prism), adsk.fusion.BooleanTypes.IntersectionBooleanType)
    vi = inter.volume
    if vi <= 1e-6 * v:
        return 'none'
    if vi >= (1 - 1e-6) * v:
        return 'all'
    return 'part'


def classify_mesh(t):
    clip = t['clip']
    n_in = sum(clip.flag)
    if n_in == 0:
        return 'none'
    if n_in == clip.nv:
        return 'all'
    return 'part'


def apply_trim(app, s, opts):
    design = adsk.fusion.Design.cast(app.activeProduct)
    parametric = is_parametric(design)
    tl = design.timeline if parametric else None
    tl_start = tl.count if tl else 0
    mode = opts['mode']
    prism = make_prism(s)
    if prism is None:
        raise RuntimeError(s['error'])
    pmesh = G.prism_mesh(s['poly'], s['frame'], s['z0'], s['z1'])
    done = []
    tools = {}                                   # (component token, kind) -> tool
    jobs = []
    for key, t in s['targets'].items():
        share = classify_mesh(t) if t['mesh'] else classify_exact(t, prism)
        jobs.append((t, share))

    def tool_for(t):
        nb = native(t['body'])
        comp = nb.parentComponent
        k = (comp.entityToken if hasattr(comp, 'entityToken') else comp.name, t['mesh'])
        if k not in tools:
            if t['mesh']:
                m = world_matrix(t['body']).copy()
                m.invert()
                co = pmesh[0]
                loc = []
                for i in range(0, len(co), 3):
                    p = adsk.core.Point3D.create(co[i], co[i + 1], co[i + 2])
                    p.transformBy(m)
                    loc.extend((p.x, p.y, p.z))
                tools[k] = (comp, _add_tool_mesh(comp, loc, list(pmesh[1]), parametric))
            else:
                tools[k] = (comp, _add_tool_brep(comp, _local(t['body'], prism), parametric))
        return tools[k][1]

    ops = []                                     # combines, run once all are known
    for t, share in jobs:
        nb = native(t['body'])
        comp = nb.parentComponent
        name = nb.name
        goes_all = (mode == MODE_IN and share == 'all') or (mode == MODE_OUT and share == 'none')
        stays = ((mode == MODE_IN and share == 'none') or (mode == MODE_OUT and share == 'all')
                 or (mode == MODE_BOTH and share != 'part'))
        if stays:
            continue
        if opts['keep_orig']:
            orig = _copy_body(comp, nb, '%s (original)' % name)
            orig.isLightBulbOn = False
        if goes_all:
            if parametric and t['mesh']:
                # neither Remove ('invalid input itemToRemove') nor deleteMe
                # ('InternalValidationError') accepts a feature-owned mesh body
                nb.isLightBulbOn = False
                done.append('%s hidden (wholly removed; a mesh body cannot be deleted here)' % name)
                continue
            _remove(comp, nb, parametric)
            done.append('%s removed' % name)
            continue
        tool = tool_for(t)
        if mode == MODE_BOTH:
            inner = _copy_body(comp, nb, '%s inside' % name)
            ops.append((comp, inner, tool, 'intersect', t['mesh']))
            ops.append((comp, nb, tool, 'cut', t['mesh']))
            done.append('%s split' % name)
        else:
            ops.append((comp, nb, tool, 'cut' if mode == MODE_IN else 'intersect', t['mesh']))
            done.append('%s trimmed' % name)
    # Remove refuses mesh bodies ('invalid input itemToRemove'), so the last Mesh
    # Combine that uses a mesh tool consumes it instead
    last = {}
    for i, op in enumerate(ops):
        if op[4]:
            last[id(op[2])] = i
    for i, (comp, target, tool, how, mesh) in enumerate(ops):
        _combine(comp, target, tool, how, mesh, keep=not (mesh and last.get(id(tool)) == i))
    for comp, tool in tools.values():
        try:
            if tool.isValid and not is_mesh(tool):
                _remove(comp, tool, parametric)
        except Exception:
            log('remove tool: %s' % traceback.format_exc())
    if tl and tl.count - tl_start >= 2:
        try:
            grp = tl.timelineGroups.add(tl_start, tl.count - 1)
            grp.name = 'Polygon Trim'
        except Exception:
            log('timeline group: %s' % traceback.format_exc())
    return done


def _combine(comp, target, tool, how, mesh, keep=True):
    if mesh:
        T = adsk.fusion.MeshCombineOperationTypes
        ci = comp.features.meshCombineFeatures.createInput(target, [tool])
        ci.meshCombineOperationType = (T.CutMeshCombineType if how == 'cut'
                                       else T.IntersectMeshCombineType)
        ci.isKeepToolBodies = keep
        try:
            ci.algorithmType = adsk.fusion.MeshCombineAlgorithmTypes.EnhancedMeshCombineAlgorithmType
        except Exception:
            pass
        return comp.features.meshCombineFeatures.add(ci)
    tools = adsk.core.ObjectCollection.create()
    tools.add(tool)
    ci = comp.features.combineFeatures.createInput(target, tools)
    ci.operation = (adsk.fusion.FeatureOperations.CutFeatureOperation if how == 'cut'
                    else adsk.fusion.FeatureOperations.IntersectFeatureOperation)
    ci.isKeepToolBodies = True
    return comp.features.combineFeatures.add(ci)


def on_execute(app, ui, inputs):
    s = session()
    opts = read_opts(inputs)
    save_settings(opts)
    if s is None or s['phase'] != 'edit':
        return
    t0 = time.time()
    design = adsk.fusion.Design.cast(app.activeProduct)
    tl = design.timeline if is_parametric(design) else None
    tl_start = tl.count if tl else 0
    meshes0 = set(_mesh_tokens(design))
    unfade_all(s)            # before any copy, or 'inside' / original copies inherit it
    try:
        done = apply_trim(app, s, opts)
    except Exception:
        # leave the design as it was, not half trimmed. Deleting a base feature
        # leaves the mesh bodies it made, so those go one by one.
        try:
            if tl and tl.count > tl_start:
                tl.markerPosition = tl_start
                tl.deleteAllAfterMarker()
            for c in design.allComponents:
                for m in list(c.meshBodies):
                    if m.entityToken not in meshes0:
                        m.deleteMe()
        except Exception:
            log('rollback: %s' % traceback.format_exc())
        raise
    summary = 'Polygon Trim (%s, %.1f s): %s' % (opts['mode'], time.time() - t0,
                                                ', '.join(done) if done else 'nothing changed')
    log(summary)
    try:
        adsk.core.Application.log(summary)
    except Exception:
        pass


def _mesh_tokens(design):
    return [m.entityToken for c in design.allComponents for m in c.meshBodies]


def _same_command(a, b):
    if a is b:
        return True
    try:
        return a.parentCommandDefinition.id == b.parentCommandDefinition.id
    except Exception:
        return False


def on_destroy(app, cmd=None):
    if cmd is None:
        return
    st = state()
    if st.command is not None and not _same_command(cmd, st.command):
        return
    clear_graphics(app)
    if st.session is not None:
        unfade_all(st.session)
    st.session = None
    st.handlers = []
    st.command = None


# --------------------------------------------------------------------------- #
# installation
# --------------------------------------------------------------------------- #

TOOLTIP = ('Trim bodies with an outline drawn in the view.\n\n'
           'Click at least three nodes and close the outline. Drag the nodes from any '
           'view to adjust it; the part that will go is shown in red. Remove the inside, '
           'the outside, or split the body in two. Corners can be rounded.')


def _install_native(app, ui, created_handler_factory):
    old = ui.commandDefinitions.itemById(CMD_ID)
    if old:
        old.deleteMe()
    folder = RES_DIR if os.path.isdir(RES_DIR) else ''
    cd = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, TOOLTIP, folder)
    cd.commandCreated.add(created_handler_factory())
    placed = []
    for group in PANEL_GROUPS:
        for pid in group:
            panel = ui.allToolbarPanels.itemById(pid)
            if panel:
                old_ctrl = panel.controls.itemById(CMD_ID)
                if old_ctrl:
                    old_ctrl.deleteMe()
                panel.controls.addCommand(cd)
                placed.append(pid)
                break
    return ', '.join(placed)


def _uninstall_native(ui):
    for pid in [p for g in PANEL_GROUPS for p in g]:
        try:
            panel = ui.allToolbarPanels.itemById(pid)
            c = panel.controls.itemById(CMD_ID) if panel else None
            if c:
                c.deleteMe()
        except Exception:
            pass
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()


# --------------------------------------------------------------------------- #
# dev bridge
# --------------------------------------------------------------------------- #

def _inputs():
    st = state()
    return st.command.commandInputs if st.command else None


def dev_ping(app, job):
    s = session()
    out = {'doc': app.activeDocument.name if app.activeDocument else None,
           'session': bool(s), 'phase': s['phase'] if s else None,
           'mouse_seen': state().mouse_seen}
    if s:
        out.update({'hot': s['hot'], 'stats': s['stats'],
                    'picking': s['picking'], 'picked': [b.name for b in s['picked']],
                    'faded': {nb.name: [own, nb.opacity] for nb, own in s['faded'].values()},
                    'nodes': len(s['nodes'])})
    cg = graphics_root(app)
    out['gfx'] = {cg.item(i).id: cg.item(i).count for i in range(cg.count)} if cg else {}
    return out


def dev_open(app, job):
    app.userInterface.commandDefinitions.itemById(CMD_ID).execute()
    return {'ok': True}


def dev_click(app, job):
    """Synthetic mouse: {"events": [["down", x, y], ["drag", x, y], ["up", x, y]],
    "mods": "ctrl"|"shift"|""}. Pixels in the active viewport."""
    s = session()
    inputs = _inputs()
    vp = app.activeViewport
    KM = adsk.core.KeyboardModifiers
    mods = {'ctrl': KM.CtrlKeyboardModifier, 'shift': KM.ShiftKeyboardModifier}.get(
        job.get('mods', ''), 0)
    t = {}
    for ph, x, y in job['events']:
        s['last_frame'] = 0.0
        t0 = time.time()
        handle_mouse(app, s, inputs, vp, adsk.core.Point2D.create(x, y), ph,
                     adsk.core.MouseButtons.LeftMouseButton, mods)
        t.setdefault(ph, []).append(round((time.time() - t0) * 1000, 1))
    return {'phase': s['phase'], 'nodes': s['nodes'], 'simple': s['simple'],
            'stats': s['stats'], 'ms': t, 'error': s['error']}


def dev_key(app, job):
    s = session()
    K = adsk.core.KeyCodes
    handle_key(app, s, _inputs(), {'enter': K.EnterKeyCode, 'back': K.BackspaceKeyCode}[job['key']])
    return {'phase': s['phase'], 'nodes': s['nodes'], 'targets': len(s['targets'])}


def dev_select(app, job):
    """{"names": [body names]}: add root bodies to the picking selection."""
    sel = _inputs().itemById('bodies')
    root = adsk.fusion.Design.cast(app.activeProduct).rootComponent
    for n in job['names']:
        b = root.bRepBodies.itemByName(n)
        if b is None:
            b = next((m for m in root.meshBodies if m.name == n), None)
        if b is not None:
            sel.addSelection(b)
    return {'count': sel.selectionCount}


def dev_set(app, job):
    """{"id": input id, "value": ..., "fire": true}. fire false only writes the
    input, to see whether Fusion fires inputChanged itself."""
    inputs = _inputs()
    i = inputs.itemById(job['id'])
    if job['id'] == 'mode':
        for k in range(i.listItems.count):
            i.listItems.item(k).isSelected = i.listItems.item(k).name == job['value']
    else:
        i.value = job['value']
    if job.get('fire', True):
        on_input_changed(app, inputs, job['id'])
    s = session()
    return {'phase': s['phase'], 'stats': s['stats'], 'error': s['error']}


def dev_prism(app, job):
    """Build the prism of the current outline and report it (no document change)."""
    s = session()
    t0 = time.time()
    b = make_prism(s)
    out = {'ms': round((time.time() - t0) * 1000, 1), 'error': s['error']}
    if b:
        out.update({'solid': b.isSolid, 'volume_mm3': round(b.volume * 1000, 3),
                    'faces': b.faces.count, 'kind': s['stats'].get('prism'),
                    'expected_mm3': round(G.outline_area(s['segs']) * (s['z1'] - s['z0']) * 1000, 3)})
    return out


def dev_capture(app, job):
    path = job.get('path') or os.path.join(ADDIN_DIR, 'capture.png')
    app.activeViewport.saveAsImageFile(path, job.get('w', 1200), job.get('h', 900))
    return {'path': path}


def dev_ok(app, job):
    app.userInterface.commandDefinitions  # keep the bridge symmetrical with Fit Primitives
    st = state()
    st.command.doExecute(False)
    return {'ok': True}


def dev_cancel(app, job):
    app.userInterface.terminateActiveCommand()
    return {'ok': True}


DEV_COMMANDS = {
    'ping': dev_ping,
    'open': dev_open,
    'click': dev_click,
    'key': dev_key,
    'set': dev_set,
    'select': dev_select,
    'prism': dev_prism,
    'capture': dev_capture,
    'ok': dev_ok,
    'cancel': dev_cancel,
}

# --- PSI toolbar tab (psi_tab.py, shared by the suite) ----------------------------------- #

PSI_ENTRIES = [(CMD_ID, 'mesh')]


def install(*args):
    res = _install_native(*args)
    import psi_tab
    psi_tab.adopt(args[1], PSI_ENTRIES)
    return res


def uninstall(ui):
    import psi_tab
    for cid, _g in PSI_ENTRIES:
        psi_tab.unplace(ui, cid)
    _uninstall_native(ui)
