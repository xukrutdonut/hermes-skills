# Watertight / manifold + occlusion verification (run, don't eyeball)

## Is the mesh really closed? (file vs trimesh artifact)
Never trust `is_watertight` from a default load. Reload, then count edges:
```python
from collections import Counter; import itertools
m = load(path, process=False)          # REQUIRED: bypass load-time vertex merge
n=len(m.vertices)
ec=Counter()
for f in m.faces:
    a,b,c=f
    for e in itertools.combinations(sorted((int(a),int(b),int(c))),2): ec[e]+=1
boundary = [e for e,c in ec.items() if c==1]
nonmanif= [e for e,c in ec.items() if c>2]
# closed manifold <=> boundary==[] and nonmanif==[]
```
Rule: same arrays report `boundary=0, nonmanifold=0` with `process=False`, but `process=True` (default) reports `nonmanifold~900` → the FILE is genuine; the artifact is trimesh snapping thin-wall vertices. Judge the `.3mf` (shared topology) or the saved V/F, never a reloaded STL (STL stores no shared topology; every edge looks like a boundary after reload).

Validating a generated 3MF without lxml: `zipfile` + `xml.etree` parse the object model, extract vertices/triangles, check indices in range and run the same edge count.

## Is a duct actually HOLLOW (or has the CSG filled it)?
A watertight mesh can still be a solid bar. The fill is the tell: a hollow thin-walled duct is ~the original shell volume, a filled one ~7× that (here 85k vs 537k mm³). If total volume is far above the hollow-shell estimate, treat the duct as solid and rebuild (see references/3mf-authoring.md difference method).
Section-cut a straight leg with a plane PERPENDICULAR to flow:
```python
s = mesh.section(plane_origin=[0,0,z], plane_normal=[0,0,1])
s2,_ = s.to_planar(); pf = s2.polygons_full
holes = sum(len(p.interiors) for p in pf)
# hollow == 1 polygon with exactly 1 interior hole (annulus)
```
A clean mouth/fan-leg cut gives polys=1, holes=1. Whole-part or mid-bend cuts legitimately fragment into many polys (a plane slices a curved tube at several surfaces) even when hollow — do not read fragmentation as solidity; trust the straight-leg annulus + volume.

`m.contains([...])` is NOT reliable on these union meshes (returned all-False even inside solid walls) and the ray-tracer returns empty — verify occupancy only via section cuts and volume.

## Locate the functional faces (who is the mount, who is the fan, which way do they face)
Don't decide orientation by eye — probe both mouths as section cuts along their axis and read their footprint + normal:
```python
def slice_area(mesh, axis, p):
    o = [p if axis==ax else 0 for ax in 'xyz']
    n = [int(axis==ax) for ax in 'xyz']
    s = mesh.section(plane_origin=o, plane_normal=n)
    if s is None or len(s.entities)==0: return None
    s2,_=s.to_planar(); return sum(p.area for p in s2.polygons_full)
# mouth slot = small section whose area equals the original mating slot (~322 mm2 here)
# fan plate  = the large flat section at the extreme along its axis carrying N holes
#              (fan hole + fixing screws, e.g. holes=5), bbox ~ full plate (120x120)
```
Fan-face direction = mean of triangle normals on the large extreme plate's faces in the slab `coord>max−5`: `+Z`/`−Z` tells which way it faces — the exact datum the user answers to ('debe mirar a +Z').

## Prove a reorientation actually moved the figure
A 180° rotation about an axis the part is symmetric about, or a mirror across a symmetry plane, is invisible ('es exactamente la misma figura'). Before presenting any transform, assert BOTH changed: the mouth-slot plane position (axis + coord) and the fan-face normal. If they didn't change, the chosen axis/symmetry is the problem — stop and ask the user for a concrete target side.

## Small async/shell gotchas
`tracked_array.abs()` does not exist — use `np.abs(x)`. A whole-part section can raise `Polygon unable to recover` on `to_planar`; scan one coordinate at a time and wrap each slice.

## Occlusion probe (screw access / clearance under new geometry)
The trimesh ray-tracer returned corrupt results on a clean mesh (garbage hit coords, odd array shapes). Prefer a direct region query — faster and predictable:
```python
# for a screw at (sx,sy,sz): is anything OVER it (top access)? barrel tops at ~y0
above = V[(abs(V[:,0]-sx)<5) & (abs(V[:,2]-sz)<6) & (V[:,1]>barrel_top_y+3)]
# len(above)==0 -> clear exterior/top access; else report min/max obstruction y
```
Parameters: column half-width ≈ screwhead radius + a bit (5mm), z-slab ±6 (screw depth band), bar_above = a few mm over the surface the screw sits in.
The FAN's own 4 M4 holes sit on its plate and are NOT 'blocked' by the plate above them — screen them out (their z/y lies at the fan plate, off the GPU mount face) so they don't false-positive the GPU-screw occlusion check.
