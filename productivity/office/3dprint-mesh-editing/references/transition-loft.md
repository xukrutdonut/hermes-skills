# Transition collar: loft a circular mouth onto an existing shell contour

Use when a square/rectangular front box or flange must become a round collar
(matching a fan/port circle Ø, centre (cx, cz) in the mouth plane y=Y_front)
while the shell behind keeps its own (often offset, non-circular) cross-section.

## Recipe (trimesh + manifold3d, in the part's venv)

1. **Pick the cut plane `Y_cut`** where `part.section(plane_origin=[0,Y_cut,0])`
   returns **exactly 2 loops** (larger polygon = outer wall contour, smaller = airway
   contour). Planes crossing small drilled bores, grooves or ribs return extra loops
   — inspect all loop bboxes before choosing. Then `keep = boolean.difference([part,
   box_between(-X, X, -Y, Y_cut, -Z, Z)], engine='manifold')` removes the old box.
2. **Common angular grid.** `U = np.unique(np.round([atan2(z-cz, x-cx) % 2pi for both
   contours' vertices], 9))`. Sample EVERY ring at the same `U`:
   - front rings: circles `r_in`, `r_out` at the mouth plane (`x=cx+r cos, z=cz+r sin`, y=Y_front);
   - back rings: the real contours, resampled at `U` by **linear interpolation along
     their own edges** (so every contour vertex is in U and the boundary is the exact
     polyline).
3. **Back ring plane `Y_back` is DEEPER than `Y_cut`** (1-2 mm inside the shell), using
   the shell's own section at `Y_back`. The collar then overlaps the shell volume; a
   back cap flush with the cut face (coplanar faces) leaves T-junctions/non-manifold
   edges after the union (Sculta reports `WT=BAD NM=5 ... coplanar at y=...` even when
   `trimesh.is_watertight` says True).
4. **Build the collar as 4 quad bands sharing the U index** (inner surface front→back,
   outer surface, front cap, back cap): two triangles per `(k, k+1)` per band. Then
   `fix_normals()`, check `is_watertight`.
5. Union `keep + collar + lugs` with `engine='manifold'`, drill the holes last, export
   `.stl` + `.3mf`; confirm with `sculta eval` → `WT=ok NM=0`.

## Loft-math pitfalls that cost time
- **Never correspond rings by arc length or by per-ring uniform angle.** With a
  non-circular contour the quads twist → self-intersecting surface: its section
  loops are invalid, the computed volume is nonsense (a 30 k ring read as 8 k) and
  the leak scan floods. Correspondence must be by the *same polar angle* θ.
- **Do not use the classic two-pointer "advance the smaller next angle" ring stitch**
  with rings of different vertex counts: it emits overlapping fan triangles (summed
  band area up to ~4× the annulus). The common-angle band in step 2 is exact.
- **`trimesh.creation.triangulate_polygon` (earcut) skips collinear contour vertices.**
  A cap triangulated that way leaves those vertices unused by the cap → boundary
  edges (collar not watertight) and non-manifold edges after union. Fine for a cap
  nobody touches; bad for a cap whose boundary must match another mesh.
- **Near-radial contour vertices** give equal or regressing polar angles. Nudge only
  the *front circle* angles (monotone + small epsilon) if you must; the back-ring
  points must stay exactly on the contour edges.
- `trimesh.Trimesh(..., process=True)` merges near-identical front-circle vertices
  into degenerate faces — build the collar with `process=False`.

## What the collar obliges you to check
- **Free screw corridors:** the shell's contour may sit far from the mouth circle
  (a duct offset below the fan). The collar MUST flare out to it, so the "screws
  freed" claim only holds where the ray from behind along the hole axis meets
  nothing: measure `ray.intersects_location(from y=+30, direction -y)` at each hole
  and report the free depth (e.g. upper pair unlimited, lower pair ~35 mm) — don't
  promise all four are free.
- **Fixed interface:** `Polygon(loop).symmetric_difference` of v_old vs v_new section
  at y ≥ Y_back must be 0.00 mm²; the transition zone (Y_cut..Y_back) is the only
  place allowed to differ.
- A replace-the-front reshape can also change the leak-test seed: the old seed point
  `(x=0, y=fan_y+5, z=plane)` lies OUTSIDE the part once the mouth is a circle for
  z-planes below the circle bottom — see the leak-scan pitfalls in SKILL.md
  (seed = first air cell after the first wall past the fan face; skip planes tangent
  to the mouth circle, they are degenerate).
