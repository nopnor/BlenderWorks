"""Shared deterministic bpy 5.1 geometric operators for verifier (8 core primitives)."""
import math
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def open_blend(path):
    bpy.context.preferences.filepaths.use_scripts_auto_execute = False
    bpy.ops.wm.open_mainfile(filepath=str(path), use_scripts=False)
    bpy.context.scene.frame_set(bpy.context.scene.frame_start)


def eval_meshes(obj_names, include_hidden=False):
    """Return list of (name, verts_world, edges, polys) for geometry objects."""
    graph = bpy.context.evaluated_depsgraph_get()
    out = []
    for n in obj_names:
        o = bpy.context.scene.objects.get(n)
        if o is None or (not include_hidden and o.hide_render):
            continue
        if o.type == "EMPTY":
            t = o.evaluated_get(graph).matrix_world.translation
            out.append((n, [t.copy()], [], []))
            continue
        if o.type not in ("MESH", "CURVE", "SURFACE", "FONT"):
            continue
        ev = o.evaluated_get(graph)
        me = ev.to_mesh()
        try:
            mw = ev.matrix_world
            if me is not None and len(me.vertices) > 0:
                verts = [mw @ v.co for v in me.vertices]
                edges = [tuple(e.vertices) for e in me.edges]
                polys = [tuple(p.vertices) for p in me.polygons]
                out.append((n, verts, edges, polys))
        finally:
            if me is not None:
                ev.to_mesh_clear()
    return out


def export_inventory():
    """Compact scene summary (name, type, faces, hidden_f1, world bbox) for Fast-Path & Part Binder."""
    graph = bpy.context.evaluated_depsgraph_get()
    rows = []
    for o in bpy.context.scene.objects:
        if o.type not in ("MESH", "CURVE", "SURFACE", "FONT", "EMPTY", "CAMERA", "LIGHT"):
            continue
        ev = o.evaluated_get(graph)
        if o.type in ("EMPTY", "CAMERA", "LIGHT"):
            t = ev.matrix_world.translation
            rows.append({
                "name": o.name, "type": o.type, "faces": 0, "hidden_f1": bool(o.hide_render),
                "x": [round(t.x, 3), round(t.x, 3)],
                "y": [round(t.y, 3), round(t.y, 3)],
                "z": [round(t.z, 3), round(t.z, 3)],
            })
            continue
        me = ev.to_mesh()
        try:
            mw = ev.matrix_world
            if me is not None and len(me.vertices) > 0:
                verts = [mw @ v.co for v in me.vertices]
                n_faces = len(me.polygons)
            else:
                verts = [mw @ Vector(c) for c in ev.bound_box]
                n_faces = 0
        finally:
            if me is not None:
                ev.to_mesh_clear()
        if not verts:
            continue
        xs, ys, zs = [v.x for v in verts], [v.y for v in verts], [v.z for v in verts]
        rows.append({
            "name": o.name, "type": o.type, "faces": n_faces, "hidden_f1": bool(o.hide_render),
            "x": [round(min(xs), 3), round(max(xs), 3)],
            "y": [round(min(ys), 3), round(max(ys), 3)],
            "z": [round(min(zs), 3), round(max(zs), 3)],
        })
    rows.sort(key=lambda r: r["name"])
    return rows


def _pts_metrics(pts):
    if not pts:
        return {"empty": True, "xmin": 0, "xmax": 0, "ymin": 0, "ymax": 0, "zmin": 0, "zmax": 0,
                "xsize": 0, "ysize": 0, "zsize": 0, "xmid": 0, "ymid": 0, "zmid": 0}
    xs, ys, zs = [p.x for p in pts], [p.y for p in pts], [p.z for p in pts]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    zmin, zmax = min(zs), max(zs)
    return {
        "empty": False,
        "xmin": round(xmin, 4), "xmax": round(xmax, 4),
        "ymin": round(ymin, 4), "ymax": round(ymax, 4),
        "zmin": round(zmin, 4), "zmax": round(zmax, 4),
        "xsize": round(xmax - xmin, 4), "ysize": round(ymax - ymin, 4), "zsize": round(zmax - zmin, 4),
        "xmid": round((xmin + xmax) / 2, 4), "ymid": round((ymin + ymax) / 2, 4), "zmid": round((zmin + zmax) / 2, 4),
    }


def _slice_edges_plane(meshes, axis, cut_val):
    """Exact axis-aligned plane intersection with all mesh edges (0-subdivision safe)."""
    pts = []
    eps = 1e-6
    for _, verts, edges, _ in meshes:
        for a, b in edges:
            p, q = verts[a], verts[b]
            dp, dq = p[axis] - cut_val, q[axis] - cut_val
            if abs(dp) <= eps:
                pts.append(p)
            if abs(dq) <= eps:
                pts.append(q)
            if dp * dq < 0:
                t = (cut_val - p[axis]) / (q[axis] - p[axis])
                pts.append(p + (q - p) * t)
    return pts


def _cluster_2d(pts, u_ax, v_ax, radius):
    clusters = []
    for p in pts:
        u, v = p[u_ax], p[v_ax]
        placed = False
        for c in clusters:
            if math.hypot(u - c["cu"], v - c["cv"]) <= radius:
                c["pts"].append(p)
                n = len(c["pts"])
                c["cu"] += (u - c["cu"]) / n
                c["cv"] += (v - c["cv"]) / n
                placed = True
                break
        if not placed:
            clusters.append({"cu": u, "cv": v, "pts": [p]})
    merged = []
    for c in clusters:
        hit = next((m for m in merged if math.hypot(c["cu"] - m["cu"], c["cv"] - m["cv"]) <= radius), None)
        if hit:
            hit["pts"].extend(c["pts"])
            hit["cu"] = sum(p[u_ax] for p in hit["pts"]) / len(hit["pts"])
            hit["cv"] = sum(p[v_ax] for p in hit["pts"]) / len(hit["pts"])
        else:
            merged.append(c)
    return merged


# 1. bbox
def op_bbox(obj_names, params):
    meshes = eval_meshes(obj_names, include_hidden=params.get("include_hidden", False))
    pts = [v for _, verts, _, _ in meshes for v in verts]
    return _pts_metrics(pts)


# 2. slice_bbox
def op_slice_bbox(obj_names, params):
    meshes = eval_meshes(obj_names)
    pts = []
    x_min, x_max = params.get("x_min", -1e9), params.get("x_max", 1e9)
    y_min, y_max = params.get("y_min", -1e9), params.get("y_max", 1e9)
    z_min, z_max = params.get("z_min", -1e9), params.get("z_max", 1e9)
    for _, verts, edges, _ in meshes:
        for v in verts:
            if x_min <= v.x <= x_max and y_min <= v.y <= y_max and z_min <= v.z <= z_max:
                pts.append(v)
        for ax, lo, hi in ((0, params.get("x_min"), params.get("x_max")),
                           (1, params.get("y_min"), params.get("y_max")),
                           (2, params.get("z_min"), params.get("z_max"))):
            for pl in (lo, hi):
                if pl is not None:
                    for p in _slice_edges_plane([("", verts, edges, [])], ax, pl):
                        if x_min - 1e-4 <= p.x <= x_max + 1e-4 and y_min - 1e-4 <= p.y <= y_max + 1e-4 and z_min - 1e-4 <= p.z <= z_max + 1e-4:
                            pts.append(p)
    return _pts_metrics(pts)


# 3. slice_clusters (columns, plinths, posts, piers, footings)
def op_slice_clusters(obj_names, params):
    axis = params.get("axis", 2)
    cut_val = params["z_cut"] if "z_cut" in params else params["cut"]
    radius = params.get("cluster_radius", 0.60)
    meshes = eval_meshes(obj_names)
    pts = _slice_edges_plane(meshes, axis, cut_val)
    if "min_x" in params: pts = [p for p in pts if p.x >= params["min_x"]]
    if "max_x" in params: pts = [p for p in pts if p.x <= params["max_x"]]
    if "min_y" in params: pts = [p for p in pts if p.y >= params["min_y"]]
    if "max_y" in params: pts = [p for p in pts if p.y <= params["max_y"]]
    if not pts:
        return {"count": 0, "front_count": 0, "rear_count": 0, "min_diam": 0.0, "max_diam": 0.0, "clusters": []}

    u_ax, v_ax = (0, 1) if axis == 2 else ((1, 2) if axis == 0 else (0, 2))
    merged = _cluster_2d(pts, u_ax, v_ax, radius)
    min_diam_filter = params.get("min_diam_filter", 0.0)
    max_diam_filter = params.get("max_diam_filter", 1e9)
    summary, diams = [], []
    for c in merged:
        us = [p[u_ax] for p in c["pts"]]
        vs = [p[v_ax] for p in c["pts"]]
        du, dv = max(us) - min(us), max(vs) - min(vs)
        d = max(du, dv)
        if not (min_diam_filter <= d <= max_diam_filter):
            continue
        diams.append(d)
        summary.append({"u": round(c["cu"], 3), "v": round(c["cv"], 3), "du": round(du, 3), "dv": round(dv, 3)})

    vs_sorted = sorted(s["v"] for s in summary)
    v_mid = (vs_sorted[0] + vs_sorted[-1]) / 2.0 if vs_sorted else 0.0
    front_count = sum(1 for s in summary if s["v"] < v_mid)
    rear_count = sum(1 for s in summary if s["v"] >= v_mid)
    return {
        "count": len(summary),
        "front_count": front_count,
        "rear_count": rear_count,
        "min_diam": round(min(diams), 4) if diams else 0.0,
        "max_diam": round(max(diams), 4) if diams else 0.0,
        "clusters": summary,
    }


# 4. radial_sections (tapered towers, octagonal/circular shells, hollow core)
def op_radial_sections(obj_names, params):
    meshes = eval_meshes(obj_names)
    pts_all = [v for _, verts, _, _ in meshes for v in verts]
    mb = _pts_metrics(pts_all)
    out = {"xmin": mb["xmin"], "xmax": mb["xmax"], "ymin": mb["ymin"], "ymax": mb["ymax"],
           "zmin": mb["zmin"], "zmax": mb["zmax"], "xmid": mb["xmid"], "ymid": mb["ymid"]}
    for tag, z_val in params.get("z_levels", {}).items():
        pts = _slice_edges_plane(meshes, 2, z_val)
        if not pts:
            out[f"dia_{tag}"] = 0.0
            out[f"xw_{tag}"] = 0.0
            out[f"yw_{tag}"] = 0.0
            out[f"oct_ratio_{tag}"] = 0.0
            continue
        xs, ys = [p.x for p in pts], [p.y for p in pts]
        xw, yw = max(xs) - min(xs), max(ys) - min(ys)
        cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
        dia = 2.0 * max(math.hypot(p.x - cx, p.y - cy) for p in pts)
        diag = max(abs((p.x - cx) + (p.y - cy)) for p in pts)
        out[f"dia_{tag}"] = round(dia, 4)
        out[f"xw_{tag}"] = round(xw, 4)
        out[f"yw_{tag}"] = round(yw, 4)
        out[f"oct_ratio_{tag}"] = round(diag / (yw / 2.0), 4) if yw > 1e-4 else 0.0

    if "hollow_z" in params:
        bvhs = [BVHTree.FromPolygons(verts, polys) for _, verts, _, polys in meshes if polys]
        z = params["hollow_z"]
        cx, cy = params.get("center_xy", [mb["xmid"], mb["ymid"]])
        orig = Vector((cx, cy, z))
        dirs = [Vector((1.0, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)),
                Vector((0.0, 1.0, 0.0)), Vector((0.0, -1.0, 0.0))]
        hits = []
        for dvec in dirs:
            best = None
            for bvh in bvhs:
                hit, _, _, dist = bvh.ray_cast(orig, dvec, 100.0)
                if hit is not None and (best is None or dist < best):
                    best = dist
            if best is not None:
                hits.append(best)
        out["hollow_clearance"] = round(min(hits), 4) if hits else 0.0
    return out


# 5. profile_curve (bell roofs, gable roofs, shed slopes)
def op_profile_curve(obj_names, params):
    meshes = eval_meshes(obj_names)
    bvhs = [BVHTree.FromPolygons(verts, polys) for _, verts, _, polys in meshes if polys]
    pts = [v for _, verts, _, _ in meshes for v in verts]
    if not bvhs or not pts:
        return {"rise_ft": 0.0, "mid_sag_x_ft": -9.0, "mid_sag_y_ft": -9.0, "zmin": 0.0, "zmax": 0.0}

    m = _pts_metrics(pts)
    cx, cy = m["xmid"], m["ymid"]
    z_hi = m["zmax"] + 2.0
    span_z = m["zsize"] + 4.0

    def z_at(x, y):
        best = None
        orig = Vector((x, y, z_hi))
        for bvh in bvhs:
            hit, _, _, _ = bvh.ray_cast(orig, Vector((0.0, 0.0, -1.0)), span_z)
            if hit is not None and (best is None or hit.z > best):
                best = hit.z
        return best

    # Custom explicit XY sample points if provided
    if "sample_xy" in params:
        zs = [z_at(x, y) for x, y in params["sample_xy"]]
        valid = [z for z in zs if z is not None]
        return {
            "zmin": m["zmin"], "zmax": m["zmax"], "xsize": m["xsize"], "ysize": m["ysize"],
            "xmin": m["xmin"], "xmax": m["xmax"], "ymin": m["ymin"], "ymax": m["ymax"],
            "all_hit": None not in zs,
            "zs": [round(z, 4) if z is not None else None for z in zs],
            "z0": round(zs[0], 4) if zs and zs[0] is not None else -999.0,
            "zmid": round(zs[len(zs) // 2], 4) if zs and zs[len(zs) // 2] is not None else -999.0,
            "zlast": round(zs[-1], 4) if zs and zs[-1] is not None else -999.0,
            "peak_over_ends": round(max(valid) - max(zs[0], zs[-1]), 4) if None not in zs and len(zs) >= 3 else -999.0,
        }

    # Default bell-roof radial sag along +X and +Y from apex rim
    ratios = params.get("ratios", [0.18, 0.35, 0.55, 0.75, 0.95])
    def sag_along(axis):
        zs = []
        for r in ratios:
            if axis == "x":
                zs.append(z_at(cx + r * (m["xmax"] - cx), cy))
            else:
                zs.append(z_at(cx, cy + r * (m["ymax"] - cy)))
        if None in zs:
            return -9.0, zs
        return round((zs[0] + zs[-1]) / 2.0 - zs[len(zs) // 2], 4), [round(v, 3) for v in zs]

    sag_x, zx = sag_along("x")
    sag_y, zy = sag_along("y")
    return {
        "rise_ft": round(m["zsize"], 4), "zmin": m["zmin"], "zmax": m["zmax"],
        "xsize": m["xsize"], "ysize": m["ysize"],
        "mid_sag_x_ft": sag_x, "mid_sag_y_ft": sag_y,
        "profile_z_x": zx, "profile_z_y": zy,
    }


# 6. ray_openings (general multi-ray clearance grid for ANY door/window/arch opening)
def op_ray_openings(obj_names, params):
    meshes = eval_meshes(obj_names)
    bvhs = [BVHTree.FromPolygons(verts, polys) for _, verts, _, polys in meshes if polys]
    n = params.get("grid_n", 5)

    def blocked(orig, direc, dist):
        o = Vector(orig)
        d = Vector(direc).normalized()
        for bvh in bvhs:
            hit, _, _, _ = bvh.ray_cast(o, d, dist)
            if hit is not None:
                return True
        return False

    out = {}
    for z in params.get("zones", []):
        name = z["name"]
        ax = z["axis"]  # "x" or "y"
        start = z["start"]
        direc = z["dir"]  # +1 or -1
        dist = z.get("dist", 2.2)
        u0, u1 = z["u_range"]
        z0, z1 = z["z_range"]
        opened = 0
        for iu in range(n):
            u = u0 + (u1 - u0) * iu / max(1, n - 1)
            for iz in range(n):
                zv = z0 + (z1 - z0) * iz / max(1, n - 1)
                orig = (start, u, zv) if ax == "x" else (u, start, zv)
                vec_d = (direc, 0.0, 0.0) if ax == "x" else (0.0, direc, 0.0)
                if not blocked(orig, vec_d, dist):
                    opened += 1
        out[f"{name}_open_frac"] = round(opened / (n * n), 3)

    # Optional 1D facade gap scan (counts distinct door/window openings along a wall at given z)
    for sc in params.get("scans", []):
        name = sc["name"]
        ax = sc["axis"]  # wall normal axis: "x" or "y"
        site = sc["site"]
        u0, u1 = sc["u_range"]
        z_val = sc["z"]
        step = sc.get("step", 0.15)
        depth = sc.get("depth", 1.6)
        min_gap = sc.get("min_gap", 0.5)
        nstep = max(2, round((u1 - u0) / step))
        hits = []
        for j in range(nstep + 1):
            u = u0 + (u1 - u0) * j / nstep
            if ax == "x":
                orig, vec_d = (site - depth / 2.0, u, z_val), (1.0, 0.0, 0.0)
            else:
                orig, vec_d = (u, site - depth / 2.0, z_val), (0.0, 1.0, 0.0)
            hits.append(blocked(orig, vec_d, depth))
        gaps = []
        s_idx = None
        for j, h in enumerate(hits):
            if not h and s_idx is None:
                s_idx = j
            elif h and s_idx is not None:
                if s_idx > 0 and (j - s_idx) * step >= min_gap:
                    gaps.append([round(u0 + s_idx * step, 2), round(u0 + j * step, 2)])
                s_idx = None
        out[f"{name}_gap_count"] = len(gaps)
        out[f"{name}_gaps"] = gaps
    return out


# 7. point_probes (downward or directional probes for balconies, benches, decks)
def op_point_probes(obj_names, params):
    meshes = eval_meshes(obj_names)
    bvhs = [BVHTree.FromPolygons(verts, polys) for _, verts, _, polys in meshes if polys]
    pts = [v for _, verts, _, _ in meshes for v in verts]
    mb = _pts_metrics(pts)
    out = {"zmin": mb["zmin"], "zmax": mb["zmax"], "xsize": mb["xsize"], "ysize": mb["ysize"]}
    for pr in params["probes"]:
        orig = Vector(pr["orig"])
        direc = Vector(pr["dir"]).normalized()
        dist = pr.get("dist", 10.0)
        best = None
        for bvh in bvhs:
            hit, _, _, d = bvh.ray_cast(orig, direc, dist)
            if hit is not None and (best is None or d < best[0]):
                best = (d, hit)
        out[f"{pr['name']}_hit"] = best is not None
        out[f"{pr['name']}_z"] = round(best[1].z, 4) if best is not None else -999.0
    return out


# 8. levels_z (multi-story floors / landings Z-elevation clustering)
def op_levels_z(obj_names, params):
    meshes = eval_meshes(obj_names)
    end = params.get("end", "top")  # "top" or "bottom"
    tol = params.get("merge_tol", 0.15)
    vals = []
    for _, verts, _, _ in meshes:
        zs = [v.z for v in verts]
        vals.append(max(zs) if end == "top" else min(zs))
    vals.sort()
    clusters = []
    for v in vals:
        if not clusters or v - clusters[-1][-1] > tol:
            clusters.append([v])
        else:
            clusters[-1].append(v)
    levels = [round(sum(c) / len(c), 4) for c in clusters]
    out = {"levels": levels, "count": len(levels)}
    for idx, target in enumerate(params.get("targets", [])):
        err = min((abs(lv - target) for lv in levels), default=999.0)
        out[f"err_{idx}"] = round(err, 4)
    return out


# 9. object_filter_count (count distinct objects/markers matching size/position predicates)
def op_object_filter_count(obj_names, params):
    meshes = eval_meshes(obj_names)
    min_xsize = params.get("min_xsize", 0.0)
    max_xsize = params.get("max_xsize", 1e9)
    min_ysize = params.get("min_ysize", 0.0)
    max_ysize = params.get("max_ysize", 1e9)
    min_zsize = params.get("min_zsize", 0.0)
    max_zsize = params.get("max_zsize", 1e9)
    min_zmin = params.get("min_zmin", -1e9)
    max_zmin = params.get("max_zmin", 1e9)
    matched = []
    for nm, verts, _, _ in meshes:
        m = _pts_metrics(verts)
        if (min_xsize <= m["xsize"] <= max_xsize and
            min_ysize <= m["ysize"] <= max_ysize and
            min_zsize <= m["zsize"] <= max_zsize and
            min_zmin <= m["zmin"] <= max_zmin):
            matched.append({"name": nm, "xmid": m["xmid"], "ymid": m["ymid"], "zmid": m["zmid"],
                            "xsize": m["xsize"], "ysize": m["ysize"], "zsize": m["zsize"]})
    # Count unique Y or X stations if requested
    out = {"count": len(matched), "matched": matched[:12]}
    if "quadrants_ne_sw" in params:
        out["has_ne"] = any(m["xmid"] > 0 and m["ymid"] > 0 for m in matched)
        out["has_sw"] = any(m["xmid"] < 0 and m["ymid"] < 0 for m in matched)
    if "unique_y_tol" in params:
        ys = sorted(m["ymid"] for m in matched)
        st = []
        for y in ys:
            if not st or y - st[-1][-1] > params["unique_y_tol"]:
                st.append([y])
            else:
                st[-1].append(y)
        out["unique_y_stations"] = len(st)
    return out


# 10. pair_relation (relative placement, clearance, alignment between two bound parts)
def op_pair_relation(obj_names_a, params):
    obj_names_b = params.get("_objs_b", [])
    ma = op_bbox(obj_names_a, {})
    mb = op_bbox(obj_names_b, {})
    if ma.get("empty") or mb.get("empty"):
        return {"empty": True}
    dx = ma["xmid"] - mb["xmid"]
    dy = ma["ymid"] - mb["ymid"]
    dz = ma["zmid"] - mb["zmid"]
    gap_x = max(ma["xmin"] - mb["xmax"], mb["xmin"] - ma["xmax"], 0.0)
    gap_y = max(ma["ymin"] - mb["ymax"], mb["ymin"] - ma["ymax"], 0.0)
    gap_z = max(ma["zmin"] - mb["zmax"], mb["zmin"] - ma["zmax"], 0.0)
    ov_x = max(0.0, min(ma["xmax"], mb["xmax"]) - max(ma["xmin"], mb["xmin"]))
    ov_y = max(0.0, min(ma["ymax"], mb["ymax"]) - max(ma["ymin"], mb["ymin"]))
    ov_z = max(0.0, min(ma["zmax"], mb["zmax"]) - max(ma["zmin"], mb["zmin"]))
    return {
        "empty": False,
        "dx": round(dx, 4), "dy": round(dy, 4), "dz": round(dz, 4),
        "dist_xy": round(math.hypot(dx, dy), 4),
        "dist_xz": round(math.hypot(dx, dz), 4),
        "dist_yz": round(math.hypot(dy, dz), 4),
        "dist_3d": round(math.sqrt(dx * dx + dy * dy + dz * dz), 4),
        "gap_x": round(gap_x, 4), "gap_y": round(gap_y, 4), "gap_z": round(gap_z, 4),
        "ov_x": round(ov_x, 4), "ov_y": round(ov_y, 4), "ov_z": round(ov_z, 4),
        "xmin_diff": round(ma["xmin"] - mb["xmin"], 4),
        "xmax_diff": round(ma["xmax"] - mb["xmax"], 4),
        "ymin_diff": round(ma["ymin"] - mb["ymin"], 4),
        "ymax_diff": round(ma["ymax"] - mb["ymax"], 4),
        "zmin_diff": round(ma["zmin"] - mb["zmin"], 4),
        "zmax_diff": round(ma["zmax"] - mb["zmax"], 4),
        "a_zmin_minus_b_zmax": round(ma["zmin"] - mb["zmax"], 4),
        "a_zmax_minus_b_zmin": round(ma["zmax"] - mb["zmin"], 4),
    }


# 11. cyl_axis (shafts, pulleys, gears, bearings, bores, cylindrical vessels)
def op_cyl_axis(obj_names, params):
    axis = params.get("axis", "z").lower()
    ax_idx = {"x": 0, "y": 1, "z": 2}[axis]
    u_idx, v_idx = [i for i in (0, 1, 2) if i != ax_idx]
    meshes = eval_meshes(obj_names)
    pts = [v for _, verts, _, _ in meshes for v in verts]
    if "slice_min" in params or "slice_max" in params:
        lo = params.get("slice_min", -1e9)
        hi = params.get("slice_max", 1e9)
        pts = [p for p in pts if lo <= p[ax_idx] <= hi]
    if not pts:
        return {"empty": True, "outer_diam": 0.0, "inner_diam": 0.0, "length": 0.0}
    us = [p[u_idx] for p in pts]
    vs = [p[v_idx] for p in pts]
    ws = [p[ax_idx] for p in pts]
    cu = params.get("center_u", (min(us) + max(us)) / 2.0)
    cv = params.get("center_v", (min(vs) + max(vs)) / 2.0)
    rs = [math.hypot(p[u_idx] - cu, p[v_idx] - cv) for p in pts]
    outer_r = max(rs)
    nonzero_rs = [r for r in rs if r > outer_r * 0.02]
    inner_r = min(nonzero_rs) if nonzero_rs else 0.0

    # Angular roundness check (12 sectors)
    bins = [[] for _ in range(12)]
    for p, r in zip(pts, rs):
        if r > outer_r * 0.5:
            ang = math.atan2(p[v_idx] - cv, p[u_idx] - cu)
            b = int(((ang + math.pi) / (2.0 * math.pi)) * 12) % 12
            bins[b].append(r)
    bin_max = [max(b) for b in bins if b]
    round_err = (max(bin_max) - min(bin_max)) if len(bin_max) >= 8 else outer_r

    out = {
        "empty": False,
        "cu": round(cu, 4), "cv": round(cv, 4),
        "ax_min": round(min(ws), 4), "ax_max": round(max(ws), 4),
        "length": round(max(ws) - min(ws), 4),
        "u_span": round(max(us) - min(us), 4),
        "v_span": round(max(vs) - min(vs), 4),
        "outer_diam": round(2.0 * outer_r, 4),
        "inner_diam": round(2.0 * inner_r, 4),
        "roundness_err": round(round_err, 4),
        "vcount": len(pts),
    }
    if params.get("check_bore"):
        bvhs = [BVHTree.FromPolygons(verts, polys) for _, verts, _, polys in meshes if polys]
        orig = [0.0, 0.0, 0.0]
        orig[u_idx], orig[v_idx], orig[ax_idx] = cu, cv, min(ws) - 1.0
        dvec = [0.0, 0.0, 0.0]
        dvec[ax_idx] = 1.0
        dist = (max(ws) - min(ws)) + 2.0
        hit_any = any(bvh.ray_cast(Vector(orig), Vector(dvec), dist)[0] is not None for bvh in bvhs)
        out["bore_clear"] = not hit_any
    return out


# 12. elevation_grid (terrain / hull / floor surface height sampling)
def op_elevation_grid(obj_names, params):
    meshes = eval_meshes(obj_names)
    bvhs = [BVHTree.FromPolygons(verts, polys) for _, verts, _, polys in meshes if polys]
    z_top = params.get("z_top", 1e5)
    ray_len = params.get("ray_len", 2e5)
    samples = params.get("samples", [])
    zs = []
    out = {}
    for idx, (x, y) in enumerate(samples):
        best_z = None
        for bvh in bvhs:
            hit, _, _, _ = bvh.ray_cast(Vector((x, y, z_top)), Vector((0.0, 0.0, -1.0)), ray_len)
            if hit is not None and (best_z is None or hit.z > best_z):
                best_z = hit.z
        out[f"hit_{idx}"] = best_z is not None
        out[f"z_{idx}"] = round(best_z, 4) if best_z is not None else -9999.0
        if best_z is not None:
            zs.append(best_z)
    out["hit_count"] = len(zs)
    out["hit_frac"] = round(len(zs) / max(len(samples), 1), 4)
    out["z_min"] = round(min(zs), 4) if zs else -9999.0
    out["z_max"] = round(max(zs), 4) if zs else -9999.0
    return out


# 13. starter_diff (compare current scene snapshot against starter.blend snapshot)
def snapshot_scene_objects():
    deps = bpy.context.evaluated_depsgraph_get()
    snap = {}
    for o in bpy.context.scene.objects:
        if o.type in ("CAMERA", "LIGHT"):
            continue
        ev = o.evaluated_get(deps)
        if o.type == "MESH":
            me = ev.to_mesh()
            if me is not None and len(me.vertices) > 0:
                verts = [ev.matrix_world @ v.co for v in me.vertices]
                xs, ys, zs = [v.x for v in verts], [v.y for v in verts], [v.z for v in verts]
                bbox = [min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)]
                vcount = len(me.vertices)
                ev.to_mesh_clear()
            else:
                if me is not None:
                    ev.to_mesh_clear()
                corners = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
                bbox = [min(c.x for c in corners), max(c.x for c in corners),
                        min(c.y for c in corners), max(c.y for c in corners),
                        min(c.z for c in corners), max(c.z for c in corners)]
                vcount = 0
        else:
            corners = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
            bbox = [min(c.x for c in corners), max(c.x for c in corners),
                    min(c.y for c in corners), max(c.y for c in corners),
                    min(c.z for c in corners), max(c.z for c in corners)]
            vcount = 0
        snap[o.name] = {
            "type": o.type,
            "bbox": [round(x, 5) for x in bbox],
            "vcount": vcount,
            "hidden": bool(o.hide_render),
        }
    return snap


def op_starter_diff(sub_snap, starter_snap, obj_names, params):
    import fnmatch
    tol = params.get("bbox_tol", 0.005)
    check_vcount = params.get("check_vcount", False)
    mode = params.get("mode", "non_target")
    if mode == "non_target":
        excludes = params.get("exclude", [])
        targets = [
            nm for nm in starter_snap
            if not any(fnmatch.fnmatch(nm, pat) for pat in excludes)
        ]
    else:
        targets = obj_names if obj_names else list(starter_snap.keys())

    missing, changed = [], []
    max_delta = 0.0
    for nm in targets:
        if nm not in starter_snap:
            continue
        if nm not in sub_snap:
            missing.append(nm)
            continue
        s0, s1 = starter_snap[nm], sub_snap[nm]
        delta = max(abs(a - b) for a, b in zip(s0["bbox"], s1["bbox"]))
        if delta > max_delta:
            max_delta = delta
        v_bad = check_vcount and (s0["vcount"] != s1["vcount"])
        if delta > tol or v_bad or s0["type"] != s1["type"]:
            changed.append({"name": nm, "delta": round(delta, 5), "v0": s0["vcount"], "v1": s1["vcount"]})
    return {
        "checked_count": len(targets),
        "missing_count": len(missing),
        "changed_count": len(changed),
        "max_bbox_delta": round(max_delta, 5),
        "missing": missing[:10],
        "changed": changed[:10],
    }


# --- Animate Operators (14..17) ---

def _frame_list(params, default_n=25):
    scene = bpy.context.scene
    f0, f1 = int(scene.frame_start), int(scene.frame_end)
    if "frames" in params:
        return [int(f) for f in params["frames"]]
    n = max(2, int(params.get("n_samples", default_n)))
    if f1 <= f0:
        return [f0]
    return sorted({int(round(f0 + (f1 - f0) * i / (n - 1))) for i in range(n)})


def _eval_part_at_frame(obj_names, frame):
    scene = bpy.context.scene
    scene.frame_set(frame)
    deps = bpy.context.evaluated_depsgraph_get()
    xs, ys, zs = [], [], []
    quats = []
    scales = []
    vis_any = False
    energy_sum = 0.0
    for nm in obj_names:
        o = bpy.data.objects.get(nm)
        if o is None:
            continue
        ev = o.evaluated_get(deps)
        if not o.hide_render:
            vis_any = True
        if o.type == "LIGHT" and getattr(ev, "data", None) is not None:
            energy_sum += float(getattr(ev.data, "energy", 0.0))
        mw = ev.matrix_world
        quats.append(mw.to_quaternion())
        scales.append(mw.to_scale())
        if o.type in ("MESH", "CURVE", "SURFACE", "FONT"):
            for c in ev.bound_box:
                p = mw @ Vector(c)
                xs.append(p.x); ys.append(p.y); zs.append(p.z)
        else:
            t = mw.translation
            xs.append(t.x); ys.append(t.y); zs.append(t.z)
    if not xs:
        return None
    return {
        "frame": frame,
        "xmin": min(xs), "xmax": max(xs),
        "ymin": min(ys), "ymax": max(ys),
        "zmin": min(zs), "zmax": max(zs),
        "cx": (min(xs) + max(xs)) / 2.0,
        "cy": (min(ys) + max(ys)) / 2.0,
        "cz": (min(zs) + max(zs)) / 2.0,
        "q": quats[0] if quats else None,
        "scales": scales,
        "visible": vis_any,
        "energy": energy_sum,
    }


def _accum_rot_deg(states):
    total = 0.0
    max_from_start = 0.0
    q0 = states[0]["q"]
    prev = q0
    for s in states[1:]:
        q = s["q"]
        if q is not None and prev is not None:
            step = math.degrees(prev.rotation_difference(q).angle)
            if step > 180.0:
                step = 360.0 - step
            total += step
        if q is not None and q0 is not None:
            ang = math.degrees(q0.rotation_difference(q).angle)
            if ang > 180.0:
                ang = 360.0 - ang
            if ang > max_from_start:
                max_from_start = ang
        prev = q
    return total, max_from_start


# 14. timeline_and_rigid_keep
def op_timeline_and_rigid_keep(obj_names, params):
    scene = bpy.context.scene
    f0, f1 = int(scene.frame_start), int(scene.frame_end)
    fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    frames = _frame_list(params, default_n=12)
    targets = obj_names if obj_names else [
        o.name for o in scene.objects if o.type == "MESH" and not o.hide_render
    ]
    # Snapshot frame 1 scales
    scene.frame_set(f0)
    deps = bpy.context.evaluated_depsgraph_get()
    base_scales = {}
    for nm in targets:
        o = bpy.data.objects.get(nm)
        if o is not None:
            base_scales[nm] = o.evaluated_get(deps).matrix_world.to_scale().copy()

    max_scale_err = 0.0
    for fr in frames[1:]:
        scene.frame_set(fr)
        deps = bpy.context.evaluated_depsgraph_get()
        for nm, s0 in base_scales.items():
            o = bpy.data.objects.get(nm)
            if o is None:
                continue
            s1 = o.evaluated_get(deps).matrix_world.to_scale()
            for a, b in zip(s0, s1):
                err = abs(a - b) / max(abs(a), 1e-4)
                if err > max_scale_err:
                    max_scale_err = err
    scene.frame_set(f0)
    return {
        "frame_start": f0,
        "frame_end": f1,
        "frame_count": f1 - f0 + 1,
        "fps": round(fps, 3),
        "duration_s": round((f1 - f0) / max(fps, 1e-6), 3),
        "max_scale_err": round(max_scale_err, 5),
        "checked_rigid": len(base_scales),
    }


# 15. trajectory (single-part translation, rotation, visibility, light energy over timeline)
def op_trajectory(obj_names, params):
    frames = _frame_list(params, default_n=25)
    states = [_eval_part_at_frame(obj_names, fr) for fr in frames]
    states = [s for s in states if s is not None]
    scene = bpy.context.scene
    scene.frame_set(scene.frame_start)
    if not states:
        return {"empty": True, "total_disp": 0.0, "max_disp": 0.0, "total_rot_deg": 0.0}

    s0, s1 = states[0], states[-1]
    total_disp = math.sqrt((s1["cx"] - s0["cx"])**2 + (s1["cy"] - s0["cy"])**2 + (s1["cz"] - s0["cz"])**2)
    dists_from_start = [
        math.sqrt((s["cx"] - s0["cx"])**2 + (s["cy"] - s0["cy"])**2 + (s["cz"] - s0["cz"])**2)
        for s in states
    ]
    path_len = sum(
        math.sqrt((b["cx"] - a["cx"])**2 + (b["cy"] - a["cy"])**2 + (b["cz"] - a["cz"])**2)
        for a, b in zip(states, states[1:])
    )
    total_rot, max_rot = _accum_rot_deg(states)
    move_th = params.get("move_thresh", 0.005)
    rot_th = params.get("rot_thresh", 2.0)

    t_first_move = -1
    for i, s in enumerate(states):
        ang = math.degrees(s0["q"].rotation_difference(s["q"]).angle) if (s0["q"] and s["q"]) else 0.0
        if dists_from_start[i] > move_th or ang > rot_th:
            t_first_move = s["frame"]
            break

    t_settle = s1["frame"]
    for s in reversed(states):
        d_end = math.sqrt((s["cx"] - s1["cx"])**2 + (s["cy"] - s1["cy"])**2 + (s["cz"] - s1["cz"])**2)
        ang_end = math.degrees(s1["q"].rotation_difference(s["q"]).angle) if (s1["q"] and s["q"]) else 0.0
        if d_end <= move_th and ang_end <= rot_th:
            t_settle = s["frame"]
        else:
            break

    vis_count = sum(1 for s in states if s["visible"])
    energies = [s["energy"] for s in states]
    return {
        "empty": False,
        "start_x": round(s0["cx"], 4), "start_y": round(s0["cy"], 4), "start_z": round(s0["cz"], 4),
        "end_x": round(s1["cx"], 4), "end_y": round(s1["cy"], 4), "end_z": round(s1["cz"], 4),
        "dx": round(s1["cx"] - s0["cx"], 4), "dy": round(s1["cy"] - s0["cy"], 4), "dz": round(s1["cz"] - s0["cz"], 4),
        "min_x": round(min(s["cx"] for s in states), 4), "max_x": round(max(s["cx"] for s in states), 4),
        "min_y": round(min(s["cy"] for s in states), 4), "max_y": round(max(s["cy"] for s in states), 4),
        "min_z": round(min(s["cz"] for s in states), 4), "max_z": round(max(s["cz"] for s in states), 4),
        "span_x": round(max(s["cx"] for s in states) - min(s["cx"] for s in states), 4),
        "span_y": round(max(s["cy"] for s in states) - min(s["cy"] for s in states), 4),
        "span_z": round(max(s["cz"] for s in states) - min(s["cz"] for s in states), 4),
        "total_disp": round(total_disp, 4),
        "max_disp": round(max(dists_from_start), 4),
        "path_len": round(path_len, 4),
        "total_rot_deg": round(total_rot, 2),
        "max_rot_deg": round(max_rot, 2),
        "t_first_move": t_first_move,
        "t_settle": t_settle,
        "visible_start": s0["visible"],
        "visible_end": s1["visible"],
        "ever_visible": vis_count > 0,
        "visible_frac": round(vis_count / len(states), 3),
        "min_energy": round(min(energies), 3),
        "max_energy": round(max(energies), 3),
    }


# 16. pair_trajectory (relative motion, seating, extraction, gear ratio, ordering between two parts)
def op_pair_trajectory(obj_names_a, params):
    obj_names_b = params.get("_objs_b", [])
    frames = _frame_list(params, default_n=25)
    sa = [_eval_part_at_frame(obj_names_a, fr) for fr in frames]
    sb = [_eval_part_at_frame(obj_names_b, fr) for fr in frames]
    bpy.context.scene.frame_set(bpy.context.scene.frame_start)
    pairs = [(a, b) for a, b in zip(sa, sb) if a is not None and b is not None]
    if not pairs:
        return {"empty": True}

    dists = [math.sqrt((a["cx"] - b["cx"])**2 + (a["cy"] - b["cy"])**2 + (a["cz"] - b["cz"])**2) for a, b in pairs]
    dists_xy = [math.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"]) for a, b in pairs]
    a0, b0 = pairs[0]
    a1, b1 = pairs[-1]
    rot_a, _ = _accum_rot_deg([a for a, _ in pairs])
    rot_b, _ = _accum_rot_deg([b for _, b in pairs])
    end_gap_x = max(a1["xmin"] - b1["xmax"], b1["xmin"] - a1["xmax"], 0.0)
    end_gap_y = max(a1["ymin"] - b1["ymax"], b1["ymin"] - a1["ymax"], 0.0)
    end_gap_z = max(a1["zmin"] - b1["zmax"], b1["zmin"] - a1["zmax"], 0.0)
    return {
        "empty": False,
        "start_dist": round(dists[0], 4),
        "end_dist": round(dists[-1], 4),
        "min_dist": round(min(dists), 4),
        "max_dist": round(max(dists), 4),
        "start_dist_xy": round(dists_xy[0], 4),
        "end_dist_xy": round(dists_xy[-1], 4),
        "end_dx": round(a1["cx"] - b1["cx"], 4),
        "end_dy": round(a1["cy"] - b1["cy"], 4),
        "end_dz": round(a1["cz"] - b1["cz"], 4),
        "end_gap_x": round(end_gap_x, 4),
        "end_gap_y": round(end_gap_y, 4),
        "end_gap_z": round(end_gap_z, 4),
        "end_gap_3d": round(math.sqrt(end_gap_x**2 + end_gap_y**2 + end_gap_z**2), 4),
        "rot_a_deg": round(rot_a, 2),
        "rot_b_deg": round(rot_b, 2),
        "rot_ratio": round(rot_a / max(rot_b, 1e-4), 4),
    }


# 17. sequence_order (verify monotonic milestone sequence across multiple bound stage slots)
def op_sequence_order(bindings, params):
    stages = params.get("stages", [])
    metric = params.get("metric", "t_first_move")
    times = []
    for slot in stages:
        objs = bindings.get(slot, [])
        if not objs:
            times.append(-1)
            continue
        tr = op_trajectory(objs, params)
        times.append(tr.get(metric, -1))
    valid = all(t >= 0 for t in times)
    ordered_pairs = sum(1 for a, b in zip(times, times[1:]) if a >= 0 and b >= 0 and a <= b)
    total_pairs = max(len(times) - 1, 1)
    out = {
        "times": times,
        "all_moved": valid,
        "ordered_pairs": ordered_pairs,
        "total_pairs": total_pairs,
        "strictly_ordered": valid and ordered_pairs == total_pairs,
    }
    for i, t in enumerate(times):
        out[f"t_{i}"] = t
    return out


OPERATORS = {
    "bbox": op_bbox,
    "slice_bbox": op_slice_bbox,
    "slice_clusters": op_slice_clusters,
    "column_slice_clusters": op_slice_clusters,  # alias
    "radial_sections": op_radial_sections,
    "profile_curve": op_profile_curve,
    "bell_roof_curve": op_profile_curve,  # alias
    "ray_openings": op_ray_openings,
    "point_probes": op_point_probes,
    "levels_z": op_levels_z,
    "object_filter_count": op_object_filter_count,
    "pair_relation": op_pair_relation,
    "cyl_axis": op_cyl_axis,
    "elevation_grid": op_elevation_grid,
    "timeline_and_rigid_keep": op_timeline_and_rigid_keep,
    "trajectory": op_trajectory,
    "pair_trajectory": op_pair_trajectory,
}
