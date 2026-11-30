# Polygon Trim

Fusion 360 add-in: trim solid and mesh bodies with an outline you draw in the view.
Remove what is inside the outline, what is outside, or keep both as separate bodies.
The outline stays editable: drag its nodes from any view and the part that will be
removed is shown in red while you drag.

## How to use

1. **Solid > Modify > Polygon Trim** (also under Mesh > Modify and Create).
2. **Only chosen bodies** is on by default: pick the bodies to trim (bodies selected
   before opening the command are taken), then **Done choosing**. The selection
   highlight would otherwise cover the red preview. Untick it to trim every visible
   body the outline crosses. The bodies being trimmed stay at 80 % opacity for as
   long as the command is open (drawing and editing) and get their own opacity back
   on Trim or Cancel.
3. Click in the view to place nodes, at least three. The outline lies on a plane that
   faces the view at your first click and passes through the first point you hit.
   It is drawn like a sketch: yellow lines, round nodes (white with a blue ring).
   - Close it like a polyline: hover the first node (it grows and turns blue) and click
     it. **Enter** also closes it.
   - **Backspace** removes the last node.
4. The closed outline becomes a prism through the bodies along the plane normal.
   Orbit freely. The parts that will be removed are drawn red and semi-transparent.
   - **Drag a node**: hovering a node enlarges it (the cursor stays the normal one);
     grab it anywhere along its vertical edge. It moves in the plane of the outline.
   - **Ctrl+click** an edge to insert a node, **Shift+click** a node to delete it
     (minimum three). These controls are listed in the dialog at all times.
   - A self-crossing outline turns magenta and Trim is disabled until it is fixed.
5. Choose the operation; switching keeps the outline and the preview:
   - **Remove inside** / **Remove outside**
   - **Keep both (split)**: the inside becomes a new body named `<body> inside`.
   Options:
   - **Round corners** with a radius in mm. A corner whose radius does not fit between
     its edges gets the largest round that does; the dialog says how many.
   - **Keep original (hidden copy)** keeps an untouched, hidden copy of each trimmed body.
   - **Exact preview on release**: after each drag, solid bodies show the exact boolean
     result instead of the tessellated approximation.
6. **Trim** applies it. In a parametric design the result is ordinary timeline
   features (base feature with the prism, Combine, Remove), grouped as *Polygon Trim*.

## Notes

- Mesh bodies are cut with Mesh Combine; solids with Combine. Surface bodies are skipped.
- A mesh body that falls wholly in the removed part is hidden, not deleted: in a
  parametric design the API refuses both Remove and delete on it.
- If anything fails, the features made so far are rolled back.
- The fast preview cuts each body's tessellation by the outline incrementally
  (about 8 ms per drag step on a 100k-vertex mesh); see `pt_geom.MeshClip`.
- Nodes are disc meshes that face the screen at a fixed pixel size
  (`CustomGraphicsBillBoard` + `CustomGraphicsViewScale`), not point images: Fusion
  scales a point image 2x on a 200 % display and it comes out blurred and octagonal.
  About 0.25 ms per disc, two discs per node and level.
- Custom-graphics colours are brightened by Fusion: the node blue is given as
  (0, 30, 132) to show as (0, 110, 220), Bone Curve's blue.
- After every input change Fusion aborts the preview and deletes custom graphics; the
  `executePreview` handler redraws, so changing the operation no longer wipes the view.
- Fusion also rolls model changes back on every preview, body opacity included (the
  fade was lost as soon as the outline closed); the same handler re-applies it.
- `pt_core.py` and `pt_geom.py` reload each time the command opens; only
  `PolygonTrim.py` needs a Stop/Run.

## Install

```
powershell -ExecutionPolicy Bypass -File install.ps1
```
then Utilities > Add-Ins > Polygon Trim > Run (or restart Fusion).

## Development

- `py -3.10 tests/test_geom.py` - geometry tests (stdlib only).
- `py -3.10 tools/make_icons.py` - regenerate the toolbar icon and the move cursor.
- Create `devbridge.on` before installing to enable the job bridge, then drive it with
  `py -3.10 tools/pt.py ping | open | click | key | set | select | prism | capture | ok | cancel`.
  Test in a separate, unsaved document, never in a case document.
