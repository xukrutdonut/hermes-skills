# 3MF authoring + parametric loft / CSG (working recipe)

Verified end-to-end on a P100 fan-shroud duct (single mesh, 18k-vert source → 200k-vert elbow: watertight, nonmanifold 0).

## 3MF file layout (slicer-ready)
A `.3mf` is a zip with these entries (Bambu Studio reads this). Mesh goes in the object file; the root model references it via component.
```
[Content_Types].xml
_rels/.rels                      -> targets /3D/3dmodel.model
3D/3dmodel.model                 -> <build><item objectid="2"/> + <resources><object id="2"><components><component path="/3D/Objects/object_2.model"/></components></object></resources>
3D/_rels/3dmodel.model.rels      -> refs /3D/Objects/object_2.model
3D/Objects/object_2.model        -> the mesh: xmlns core+production+BambuStudio, <object id="1"><mesh><vertices><vertex x y z/>... <triangles><triangle v1 v2 v3/>...
```
Write each entry with `\r\n`, round coords to 6 decimals. Zip with `zipfile.ZIP_DEFLATED`. `requiredextensions="p"` and the BambuStudio namespace header keep it union-happy in Bambu Studio even without the full Bambu metadata.

## Parametric loft frame sweep (the reliable shape)
```python
# path P[s], tangent T[s]; parallel-transport the cross-section axes via rot_between
def rot_between(a,b):
    a=a/np.linalg.norm(a); b=b/np.linalg.norm(b); d=np.clip(a@b,-1,1)
    if d>1-1e-9: return np.eye(3)
    ax=np.cross(a,b); ax/=np.linalg.norm(ax); c=np.arccos(d)
    K=np.array([[0,-ax[2],ax[1]],[ax[2],0,-ax[0]],[-ax[1],ax[0],0]])
    return np.eye(3)+np.sin(c)*K+(1-np.cos(c))*(K@K)
# for each step: Xn=Rt@Xn; Yn=Rt@Yn; frames[i]=(P,Xn,Yn,T)
# ring point: v = P + Xn*rx + Yn*ry  (rx,ry along the ring)
```
KEY: choose the morph parameter `t = clip((s - s_tight_leg)/(s1 - s_tight_leg), 0, 1)` so the cross-section stays at the SMALL start ring through every arc and only flares to the big end ring in the final straight leg. Bundling the flare inside a bend forces the bend radius to ~the end half-height (inner wall collapses on smaller R).

## HOLLOW duct — build it as outer-solid MINUS inner-solid (reliable)
Do NOT try to hand-build a thin annulus shell (separate inner+outer quad walls + annular caps). `fix_normals()` re-orients the inner wall outward, the signed volume reads the cavity as solid, and the CSG union fills the whole pipe. Build TWO closed SOLIDS on the same path frames and subtract:
```python
outer = loft_solid(outer_start_ring, outer_end_ring, ...)   # closed solid, caps via centroid fan
inner = loft_solid(inner_start_ring, inner_end_ring, ...)   # the AIRWAY, smaller
if outer.volume < 0: outer.invert();  if inner.volume < 0: inner.invert()   # manifold needs +vol
pipe  = trimesh.boolean.difference([outer, inner], engine='manifold')
```
Hollowness (thin wall, est_t = 2*volume/area ~1-1.5 mm) and watertight out-of-the-box.

### Loft-solid implementation (two real time-sinks)
- Cap each end ring with a centroid-fan using **ONE triangle per ring edge**: `(a_capi, base, b_capi)`. Adding the mirrored reverse `(b, base, a)` duplicates the face and makes every cap edge non-manifold (euler jumps to ~442, ~N*3 bad edges at frames 0/Ns-1).
- The per-frame ring vertex count `N` MUST equal the source ring's point count. Using fewer points (e.g. N=160 for a 220-point ring) leaves the cross-section open → loft never watertight. `N = len(outer_start_ring)`.
- Before feeding manifold `difference`/`union`, `mesh.merge_vertices()` + ensure positive `volume`; manifold rejects "Not all meshes are volumes!" otherwise.

## CSG union — FORCE the manifold engine
```python
import trimesh.boolean as tb
tb.union([pipe, barrel, funnel], engine='manifold')  # NOT the default
```
Preserve the end solids exactly (mount flange = barrel slice, fan plate = its own slice). Align a preserved end to the pipe's end frame: `R = [Xn, Yn, T] @ inv([old_axes])`, translate so its rim sits on the pipe end center. Coincident coaxial thin walls → only engine='manifold' cleans them to nonmanifold=0.

## Extract / measure tools
- Screw holes: edge→face map; keep edges whose face-normal angle >60-70°; grow connected components; circular ~4mm loops = fixing screws. Get center + loop bbox (loop flat in one axis → access along that axis).
- Slices: `mesh.slice_plane(origin, normal, cap=True)` per z-band for per-region volume checks.
