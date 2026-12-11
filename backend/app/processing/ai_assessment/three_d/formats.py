import base64
from collections import Counter
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import struct
from typing import Any

from app.processing.ai_assessment.three_d.blend_parser import _AI_3D_GENERATOR_TOKENS

MAX_3D_TEXT_READ_BYTES = 40 * 1024 * 1024  # 40 MB safety cap


@dataclass
class Generic3DInspection:
    """Normalized read-only structural inspection summary for OBJ, STL, glTF, GLB, and FBX."""

    format_name: str
    generator_metadata: list[str] = field(default_factory=list)
    object_names: list[str] = field(default_factory=list)
    material_names: list[str] = field(default_factory=list)
    vertex_count: int = 0
    face_count: int = 0
    triangle_count: int = 0
    quad_count: int = 0
    ngon_count: int = 0
    degenerate_face_count: int = 0
    non_manifold_edge_count: int = 0
    duplicate_vertex_count: int = 0
    has_uvs: bool = False
    has_normals: bool = False
    embedded_textures: list[tuple[str, bytes]] = field(default_factory=list)
    external_texture_refs: list[str] = field(default_factory=list)
    ai_provenance_hints: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


def _check_ai_hints(values: list[str], source: str) -> list[str]:
    hits: list[str] = []
    for val in values:
        low = val.lower()
        for token, label in _AI_3D_GENERATOR_TOKENS:
            if token in low:
                msg = f"{source} '{val[:100]}' matches AI 3D generator marker '{label}'"
                if msg not in hits:
                    hits.append(msg)
    return hits


def inspect_obj_file(file_path: Path) -> Generic3DInspection:
    """Safe read-only Wavefront OBJ geometry, topology, and header comment parser."""
    size = file_path.stat().st_size
    if size > MAX_3D_TEXT_READ_BYTES:
        raise ValueError("OBJ file exceeds safe 40 MB inspection limit.")

    text = file_path.read_text(encoding="utf-8", errors="replace")
    res = Generic3DInspection(format_name="obj")

    verts: list[tuple[float, float, float]] = []
    rounded_verts: set[tuple[float, float, float]] = set()
    edge_counts: Counter[tuple[int, int]] = Counter()
    header_comments: list[str] = []

    for line_no, raw_line in enumerate(text.splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line_no < 20:
                comment = line.lstrip("#").strip()
                if comment:
                    header_comments.append(comment[:150])
            continue
        parts = line.split()
        cmd = parts[0]
        if cmd == "v" and len(parts) >= 4:
            try:
                v = (float(parts[1]), float(parts[2]), float(parts[3]))
                verts.append(v)
                rv = (round(v[0], 5), round(v[1], 5), round(v[2], 5))
                if rv in rounded_verts:
                    res.duplicate_vertex_count += 1
                else:
                    rounded_verts.add(rv)
            except ValueError:
                continue
        elif cmd == "vn":
            res.has_normals = True
        elif cmd == "vt":
            res.has_uvs = True
        elif cmd in ("o", "g") and len(parts) >= 2:
            name = " ".join(parts[1:])[:120]
            if name not in res.object_names:
                res.object_names.append(name)
        elif cmd in ("usemtl", "mtllib") and len(parts) >= 2:
            val = " ".join(parts[1:])[:120]
            if cmd == "mtllib":
                res.external_texture_refs.append(val)
            elif val not in res.material_names:
                res.material_names.append(val)
        elif cmd == "f" and len(parts) >= 4:
            idxs: list[int] = []
            for tok in parts[1:]:
                v_str = tok.split("/", 1)[0]
                try:
                    iv = int(v_str)
                    if iv < 0:
                        iv = len(verts) + iv + 1
                    idxs.append(iv)
                except ValueError:
                    continue
            n = len(idxs)
            if n < 3:
                continue
            res.face_count += 1
            if n == 3:
                res.triangle_count += 1
            elif n == 4:
                res.quad_count += 1
            else:
                res.ngon_count += 1

            if len(set(idxs)) < 3:
                res.degenerate_face_count += 1
            else:
                # Track undirected edges for non-manifold check (edge shared by >2 faces)
                for i in range(n):
                    a, b = idxs[i], idxs[(i + 1) % n]
                    edge = (a, b) if a < b else (b, a)
                    edge_counts[edge] += 1

    res.vertex_count = len(verts)
    res.non_manifold_edge_count = sum(1 for c in edge_counts.values() if c > 2)
    res.generator_metadata = header_comments[:6]
    res.ai_provenance_hints.extend(_check_ai_hints(header_comments, "OBJ header comment"))
    res.ai_provenance_hints.extend(_check_ai_hints(res.object_names, "OBJ object/group"))
    res.ai_provenance_hints.extend(_check_ai_hints(res.material_names, "OBJ material"))
    return res


def inspect_stl_file(file_path: Path) -> Generic3DInspection:
    """Safe read-only ASCII & Binary STL geometry and manifoldness parser."""
    data = file_path.read_bytes()[: MAX_3D_TEXT_READ_BYTES]
    if len(data) < 15:
        raise ValueError("STL file is too small to be valid.")

    res = Generic3DInspection(format_name="stl")

    # Distinguish binary STL (80-byte header + uint32 tri_count + 50 bytes * tri_count) vs ASCII STL
    is_binary = False
    if len(data) >= 84:
        tri_count = struct.unpack_from("<I", data, 80)[0]
        if 84 + tri_count * 50 == len(data):
            is_binary = True

    edge_counts: Counter[tuple[tuple[float, ...], tuple[float, ...]]] = Counter()
    unique_verts: set[tuple[float, float, float]] = set()

    if is_binary:
        header_txt = data[:80].split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
        if header_txt:
            res.generator_metadata.append(header_txt[:120])
        tri_count = struct.unpack_from("<I", data, 80)[0]
        res.face_count = tri_count
        res.triangle_count = tri_count
        res.has_normals = True
        max_scan = min(tri_count, 200_000)
        offset = 84
        for _ in range(max_scan):
            vals = struct.unpack_from("<12fH", data, offset)
            offset += 50
            v1 = (round(vals[3], 4), round(vals[4], 4), round(vals[5], 4))
            v2 = (round(vals[6], 4), round(vals[7], 4), round(vals[8], 4))
            v3 = (round(vals[9], 4), round(vals[10], 4), round(vals[11], 4))
            unique_verts.update((v1, v2, v3))
            if v1 == v2 or v2 == v3 or v1 == v3:
                res.degenerate_face_count += 1
            else:
                for a, b in ((v1, v2), (v2, v3), (v3, v1)):
                    e = (a, b) if a < b else (b, a)
                    edge_counts[e] += 1
        res.vertex_count = len(unique_verts)
        res.extra["stl_encoding"] = "binary"
    else:
        text = data.decode("utf-8", errors="replace")
        if not text.lstrip().lower().startswith("solid"):
            raise ValueError("Malformed STL file: neither valid binary layout nor ASCII 'solid' header.")
        lines = text.splitlines()
        first_line = lines[0].strip()
        if len(first_line) > 5:
            res.generator_metadata.append(first_line[:120])
        cur_verts: list[tuple[float, float, float]] = []
        for raw_line in lines[1:]:
            line = raw_line.strip()
            if line.startswith("vertex "):
                parts = line.split()
                if len(parts) >= 4:
                    try:
                        v = (round(float(parts[1]), 4), round(float(parts[2]), 4), round(float(parts[3]), 4))
                        cur_verts.append(v)
                        unique_verts.add(v)
                    except ValueError:
                        continue
            elif line.startswith("endfacet"):
                if len(cur_verts) == 3:
                    res.face_count += 1
                    res.triangle_count += 1
                    v1, v2, v3 = cur_verts
                    if v1 == v2 or v2 == v3 or v1 == v3:
                        res.degenerate_face_count += 1
                    else:
                        for a, b in ((v1, v2), (v2, v3), (v3, v1)):
                            e = (a, b) if a < b else (b, a)
                            edge_counts[e] += 1
                cur_verts = []
        res.vertex_count = len(unique_verts)
        res.has_normals = "facet normal" in text
        res.extra["stl_encoding"] = "ascii"

    res.non_manifold_edge_count = sum(1 for c in edge_counts.values() if c > 2)
    res.ai_provenance_hints.extend(_check_ai_hints(res.generator_metadata, "STL header"))
    return res


def inspect_gltf_or_glb(file_path: Path) -> Generic3DInspection:
    """Safe read-only glTF / GLB JSON, scene hierarchy, generator metadata & embedded texture parser."""
    data = file_path.read_bytes()[: MAX_3D_TEXT_READ_BYTES]
    bin_chunk = b""

    if data.startswith(b"glTF"):
        if len(data) < 20:
            raise ValueError("Truncated GLB header.")
        _magic, version, _total_len = struct.unpack_from("<4sII", data, 0)
        chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
        if chunk_type != 0x4E4F534A or 20 + chunk_len > len(data):
            raise ValueError("GLB missing valid JSON chunk.")
        gltf = json.loads(data[20 : 20 + chunk_len].decode("utf-8", errors="strict"))
        next_off = 20 + chunk_len
        if next_off + 8 <= len(data):
            b_len, b_type = struct.unpack_from("<II", data, next_off)
            if b_type == 0x004E4942:
                bin_chunk = data[next_off + 8 : next_off + 8 + b_len]
        fmt_name = "glb"
    else:
        gltf = json.loads(data.decode("utf-8", errors="strict"))
        if not isinstance(gltf, dict) or "asset" not in gltf:
            raise ValueError("Invalid glTF JSON: missing top-level 'asset' object.")
        fmt_name = "gltf"

    res = Generic3DInspection(format_name=fmt_name)
    asset = gltf.get("asset") or {}
    for k in ("generator", "copyright", "version"):
        if asset.get(k):
            res.generator_metadata.append(f"{k}: {asset[k]}")

    nodes = gltf.get("nodes") or []
    meshes = gltf.get("meshes") or []
    materials = gltf.get("materials") or []
    accessors = gltf.get("accessors") or []
    buffer_views = gltf.get("bufferViews") or []
    images = gltf.get("images") or []

    res.object_names = [str(n.get("name")) for n in nodes if n.get("name")]
    res.material_names = [str(m.get("name")) for m in materials if m.get("name")]

    for mesh in meshes:
        for prim in mesh.get("primitives") or []:
            attrs = prim.get("attributes") or {}
            if "POSITION" in attrs and attrs["POSITION"] < len(accessors):
                res.vertex_count += int(accessors[attrs["POSITION"]].get("count", 0))
            if "NORMAL" in attrs:
                res.has_normals = True
            if "TEXCOORD_0" in attrs:
                res.has_uvs = True
            if "indices" in prim and prim["indices"] < len(accessors):
                idx_cnt = int(accessors[prim["indices"]].get("count", 0))
                tris = idx_cnt // 3
                res.face_count += tris
                res.triangle_count += tris

    # Extract embedded raster textures (GLB bufferView or base64 data URI)
    for img_idx, img_obj in enumerate(images[:12], start=1):
        uri = img_obj.get("uri")
        if isinstance(uri, str):
            if uri.startswith("data:image/") and ";base64," in uri:
                try:
                    raw = base64.b64decode(uri.split(";base64,", 1)[1], validate=True)
                    if len(raw) >= 16:
                        res.embedded_textures.append((f"{fmt_name}:image_{img_idx}", raw))
                except Exception:
                    continue
            else:
                res.external_texture_refs.append(uri[:200])
        elif "bufferView" in img_obj and bin_chunk:
            bv_idx = img_obj["bufferView"]
            if isinstance(bv_idx, int) and 0 <= bv_idx < len(buffer_views):
                bv = buffer_views[bv_idx]
                boff = int(bv.get("byteOffset", 0))
                blen = int(bv.get("byteLength", 0))
                if blen >= 16 and boff + blen <= len(bin_chunk):
                    res.embedded_textures.append(
                        (f"{fmt_name}:bufferView_image_{img_idx}", bin_chunk[boff : boff + blen])
                    )

    res.extra = {
        "node_count": len(nodes),
        "mesh_count": len(meshes),
        "material_count": len(materials),
        "image_count": len(images),
        "asset": asset,
    }
    res.ai_provenance_hints.extend(_check_ai_hints(res.generator_metadata, f"{fmt_name.upper()} asset"))
    res.ai_provenance_hints.extend(_check_ai_hints(res.object_names, f"{fmt_name.upper()} node"))
    res.ai_provenance_hints.extend(_check_ai_hints(res.material_names, f"{fmt_name.upper()} material"))
    return res


def inspect_fbx_file(file_path: Path) -> Generic3DInspection:
    """Safe read-only FBX header & Creator/Application metadata parser (ASCII and Binary)."""
    data = file_path.read_bytes()[: 16 * 1024 * 1024]
    res = Generic3DInspection(format_name="fbx")

    if data.startswith(b"Kaydara FBX Binary  \x00"):
        if len(data) < 27:
            raise ValueError("Truncated Binary FBX header.")
        version = struct.unpack_from("<I", data, 23)[0]
        res.generator_metadata.append(f"Binary FBX version {version}")
        res.extra["fbx_encoding"] = "binary"
        res.extra["fbx_version"] = version
        # Safe printable ASCII string scan for Creator / ApplicationName hints
        text_scan = data[: 2 * 1024 * 1024].decode("latin-1", errors="ignore")
        for label in ("Blender", "Maya", "3ds Max", "Cinema 4D", "ZBrush", "Meshy", "Tripo", "Rodin", "Hunyuan3D"):
            if label.lower() in text_scan.lower():
                res.generator_metadata.append(f"Detected string marker: {label}")
        res.notes.append(
            "Binary FBX full compressed geometry tree decoding is not performed locally; "
            "inspection is limited to header, version, and read-only string provenance markers."
        )
    elif b"; FBX " in data[:512] or b"FBXHeaderExtension" in data[:4096]:
        text = data.decode("utf-8", errors="replace")
        res.extra["fbx_encoding"] = "ascii"
        for line in text.splitlines()[:200]:
            s = line.strip()
            if s.startswith("; FBX") or "Creator:" in s or "Original|ApplicationName" in s:
                res.generator_metadata.append(s[:160])
        res.notes.append(
            "ASCII FBX inspected read-only for header and creator metadata; full polygon topology "
            "parsing is not performed on FBX."
        )
    else:
        raise ValueError("File does not contain a valid Binary or ASCII FBX signature.")

    res.ai_provenance_hints.extend(_check_ai_hints(res.generator_metadata, "FBX metadata"))
    return res
