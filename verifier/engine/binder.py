"""Step-1 Blind Semantic Part Binder & Step-2 Dual-Ortho Form Audit VLM client."""
import json
import re
from pathlib import Path
from PIL import Image

from vlm_client import call_vlm

Image.MAX_IMAGE_PIXELS = None


def _prep_image(src_path, work_dir, max_dim=1800):
    src = Path(src_path)
    with Image.open(src) as im:
        if max(im.size) <= max_dim and src.suffix.lower() in (".jpg", ".jpeg", ".png"):
            return str(src)
        im.thumbnail((max_dim, max_dim))
        out = Path(work_dir) / "vlm_imgs" / (src.stem + ".jpg")
        out.parent.mkdir(parents=True, exist_ok=True)
        im.convert("RGB").save(out, quality=90)
        return str(out)


def _extract_json(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            text = text[a:b + 1]
    return json.loads(text)


def _compact_inventory(inventory_rows, threshold=100, keep_exact_tokens=None):
    """Group repetitive numbered object runs (e.g. Board_001..200) into compact wildcard entries."""
    if len(inventory_rows) <= threshold:
        return inventory_rows, {}
    tokens = [t.lower() for t in (keep_exact_tokens or []) if len(t) >= 3]

    def _is_protected(name):
        low = name.lower()
        return any(t in low for t in tokens)

    def _group(rows_in, pattern):
        groups = {}
        for r in rows_in:
            if _is_protected(r["name"]):
                groups.setdefault(r["name"], []).append(r)
                continue
            m = re.match(pattern, r["name"])
            key = (m.group(1) + "*") if (m and len(m.group(1)) >= 3) else r["name"]
            groups.setdefault(key, []).append(r)
        compact, gmap = [], {}
        for key, rows in sorted(groups.items()):
            if len(rows) == 1:
                compact.append(rows[0])
            else:
                gmap[key] = [r["name"] for r in rows]
                compact.append({
                    "name": key,
                    "count": len(rows),
                    "faces": sum(r["faces"] for r in rows),
                    "x": [min(r["x"][0] for r in rows), max(r["x"][1] for r in rows)],
                    "y": [min(r["y"][0] for r in rows), max(r["y"][1] for r in rows)],
                    "z": [min(r["z"][0] for r in rows), max(r["z"][1] for r in rows)],
                })
        return compact, gmap

    compact, group_map = _group(inventory_rows, r"^(.*?)[._\-\s]*\d+$")
    if len(compact) > 180:
        # Second-pass tighter grouping by prefix before 2nd underscore for very dense scenes
        compact, group_map = _group(inventory_rows, r"^([A-Za-z0-9]+_[A-Za-z0-9]+)_")
    return compact, group_map


def bind_parts_with_ai(inventory_rows, parts_spec, work_dir, judge="gpt61sol"):
    """Map arbitrary scene object names to contract semantic part slots. Model only returns entity references."""
    # Protect any object matching accession/ID tokens mentioned in parts_spec from wildcard collapsing
    spec_text = " ".join(parts_spec.values())
    focus_tokens = re.findall(r"\b(?:[A-Z]\d{2,}|36703|G105|A614700)\b", spec_text)
    compact_rows, group_map = _compact_inventory(inventory_rows, keep_exact_tokens=focus_tokens)
    system = (
        "You are a 3D scene part-binding assistant. Given a list of 3D objects (or grouped wildcard entries like `Board_*`) "
        "in a Blender scene with their world-space X/Y/Z bounding boxes and a dictionary of semantic part slots, "
        "map each slot to the exact list of object/group names belonging to that part. "
        "Rules:\n"
        "1. Rely on BOTH spatial bounding boxes and names; object names may be anonymized (e.g., Mesh_001) or merged.\n"
        "2. One object may belong to multiple slots if merged.\n"
        "3. Exclude display ground planes, sky domes, cameras, and lights UNLESS a semantic part slot explicitly requests a camera or light.\n"
        "4. Return ONLY valid JSON: {\"bindings\": {\"<slot>\": [\"exact_name_or_group\", ...]}}."
    )
    payload = {
        "semantic_part_slots": parts_spec,
        "scene_objects": compact_rows,
    }
    out = Path(work_dir) / "binder_call"
    last_err = None
    for attempt in range(3):
        try:
            reply = call_vlm(
                judge,
                system,
                [{"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
                out,
                max_tokens=16000,
            )
            data = _extract_json(reply)
            break
        except Exception as e:
            last_err = e
    else:
        raise last_err
    bindings = data.get("bindings", data)
    valid_names = {r["name"] for r in inventory_rows}
    cleaned = {}
    for slot in parts_spec:
        objs = bindings.get(slot, [])
        expanded = []
        for n in objs:
            if n in group_map:
                expanded.extend(group_map[n])
            elif n in valid_names:
                expanded.append(n)
            elif n.endswith("*"):
                pre = n[:-1]
                expanded.extend(r["name"] for r in inventory_rows if r["name"].startswith(pre))
        cleaned[slot] = list(dict.fromkeys(expanded))
    return cleaned


def run_visual_checks_with_vlm(visual_checks, rendered_views, inputs_dir, work_dir, judge="gpt61sol"):
    """Compare canonical orthographic renders side-by-side against archival reference drawings."""
    system = (
        "You are a strict architectural engineering reviewer. Compare the rendered orthographic views of a 3D model "
        "against the original HABS/HAER architectural drawings. Answer each binary morphology check strictly (1 = clearly matches "
        "the drawn architectural form; 0 = simplified placeholder, blank solid wall, wrong profile, or missing feature). "
        "Do NOT use ASCII double quotes inside the Chinese reason string. "
        "Return ONLY valid JSON: {\"checks\": {\"<id>\": {\"score\": 0 or 1, \"reason\": \"concise 1-sentence reason in Chinese\"}}}."
    )
    content = [{"text": "Below are the archival reference drawings followed by the submitted model's canonical Front and Side orthographic renders."}]
    seen_imgs = set()
    for vc in visual_checks:
        for ref in vc["ref_sheets"]:
            p = _prep_image(Path(inputs_dir) / ref, work_dir)
            if p not in seen_imgs:
                seen_imgs.add(p)
                content.append({"text": f"Reference drawing: {ref}"})
                content.append({"image": p})
        for v in vc["views"]:
            p = _prep_image(rendered_views[v], work_dir)
            if p not in seen_imgs:
                seen_imgs.add(p)
                content.append({"text": f"Submitted model render: {v}"})
                content.append({"image": p})

    qs = [{"id": vc["id"], "question": vc["question"]} for vc in visual_checks]
    content.append({"text": "Evaluate these morphology checks strictly:\n" + json.dumps(qs, ensure_ascii=False, indent=2)})

    out = Path(work_dir) / "vlm_visual_call"
    for attempt in range(3):
        reply = call_vlm(judge, system, [{"role": "user", "content": content}], out, max_tokens=4000)
        try:
            data = _extract_json(reply)
            return data.get("checks", data)
        except json.JSONDecodeError:
            if attempt == 2:
                raise
