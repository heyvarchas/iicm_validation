from dataclasses import dataclass, field
import gzip
from pathlib import Path
import re
import struct
from typing import Any

MAX_BLEND_READ_BYTES = 120 * 1024 * 1024  # 120 MB read-only safety cap

# Known Blender modifier type names found in ModifierData structs or SDNA struct names
_KNOWN_MODIFIER_TOKENS: tuple[tuple[str, str], ...] = (
    ("SubsurfModifierData", "Subdivision Surface"),
    ("MirrorModifierData", "Mirror"),
    ("ArrayModifierData", "Array"),
    ("BooleanModifierData", "Boolean"),
    ("RemeshModifierData", "Remesh"),
    ("MultiresModifierData", "Multiresolution (Sculpt)"),
    ("NodesModifierData", "Geometry Nodes"),
    ("BevelModifierData", "Bevel"),
    ("SolidifyModifierData", "Solidify"),
    ("DecimateModifierData", "Decimate"),
    ("ShrinkwrapModifierData", "Shrinkwrap"),
    ("ArmatureModifierData", "Armature"),
    ("DisplaceModifierData", "Displace"),
    ("SmoothModifierData", "Smooth"),
    ("TriangulateModifierData", "Triangulate"),
)

_AI_3D_GENERATOR_TOKENS: tuple[tuple[str, str], ...] = (
    ("meshy", "Meshy AI 3D"),
    ("tripo3d", "Tripo3D AI"),
    ("tripo_ai", "Tripo AI"),
    ("luma_genie", "Luma Genie 3D"),
    ("luma genie", "Luma Genie 3D"),
    ("hyper3d", "Hyper3D Rodin"),
    ("rodin_gen", "Hyper3D Rodin"),
    ("hunyuan3d", "Hunyuan3D"),
    ("instantmesh", "InstantMesh"),
    ("shap-e", "OpenAI Shap-E"),
    ("point-e", "OpenAI Point-E"),
    ("csm.ai", "Common Sense Machines 3D"),
)


@dataclass
class BlendInspectionSummary:
    """Safe, strictly read-only structural inspection summary of a Blender (.blend) file."""

    blender_version: str
    pointer_size: int
    endianness: str
    is_compressed: bool
    compression_type: str
    block_counts: dict[str, int] = field(default_factory=dict)
    scene_names: list[str] = field(default_factory=list)
    object_names: list[str] = field(default_factory=list)
    mesh_names: list[str] = field(default_factory=list)
    collection_names: list[str] = field(default_factory=list)
    material_names: list[str] = field(default_factory=list)
    image_names: list[str] = field(default_factory=list)
    node_tree_names: list[str] = field(default_factory=list)
    embedded_script_names: list[str] = field(default_factory=list)
    detected_modifiers: list[str] = field(default_factory=list)
    has_geometry_nodes: bool = False
    mesh_stats: list[dict[str, Any]] = field(default_factory=list)
    total_vertices: int = 0
    total_edges: int = 0
    total_faces: int = 0
    packed_textures: list[tuple[str, bytes]] = field(default_factory=list)
    external_texture_paths: list[str] = field(default_factory=list)
    mesh_reuse_count: int = 0
    duplicate_object_names: list[str] = field(default_factory=list)
    ai_provenance_hints: list[str] = field(default_factory=list)
    sdna_parsed: bool = False
    notes: list[str] = field(default_factory=list)


def _read_blend_raw_bytes(file_path: Path) -> tuple[bytes, bool, str]:
    """Read raw or gzip-compressed .blend bytes with a strict upper bound. Never executes anything."""
    with file_path.open("rb") as fh:
        magic = fh.read(4)

    if magic[:2] == b"\x1f\x8b":
        with gzip.open(file_path, "rb") as gz:
            data = gz.read(MAX_BLEND_READ_BYTES + 1)
        if len(data) > MAX_BLEND_READ_BYTES:
            raise ValueError(
                f"Decompressed .blend exceeds safe inspection cap ({MAX_BLEND_READ_BYTES // (1024 * 1024)} MB)."
            )
        return data, True, "gzip"

    if magic == b"\x28\xb5\x2f\xfd":
        raise ValueError(
            "Zstandard-compressed .blend (Blender 3.0+ compressed save) requires zstandard codec "
            "which is not installed; unable to inspect binary blocks read-only."
        )

    with file_path.open("rb") as fh:
        data = fh.read(MAX_BLEND_READ_BYTES + 1)
    if len(data) > MAX_BLEND_READ_BYTES:
        raise ValueError(
            f".blend file exceeds safe inspection cap ({MAX_BLEND_READ_BYTES // (1024 * 1024)} MB)."
        )
    return data, False, "none"


def _parse_sdna(payload: bytes, endian: str) -> dict[int, tuple[str, list[tuple[str, str, int]]]]:
    """
    Parse Blender DNA1 (SDNA) block read-only.
    Returns mapping: sdna_struct_index -> (struct_name, [(field_name, field_type, byte_offset), ...]).
    """
    if not payload.startswith(b"SDNA"):
        return {}
    pos = 4

    def _align4(p: int) -> int:
        return (p + 3) & ~3

    def _read_cstrings(count: int, p: int) -> tuple[list[str], int]:
        out: list[str] = []
        for _ in range(count):
            nul = payload.find(b"\x00", p)
            if nul == -1:
                break
            out.append(payload[p:nul].decode("utf-8", errors="ignore"))
            p = nul + 1
        return out, _align4(p)

    # NAME section
    if payload[pos : pos + 4] != b"NAME":
        return {}
    pos += 4
    num_names = struct.unpack_from(f"{endian}I", payload, pos)[0]
    pos += 4
    names, pos = _read_cstrings(num_names, pos)

    # TYPE section
    if payload[pos : pos + 4] != b"TYPE":
        return {}
    pos += 4
    num_types = struct.unpack_from(f"{endian}I", payload, pos)[0]
    pos += 4
    types, pos = _read_cstrings(num_types, pos)

    # TLEN section
    if payload[pos : pos + 4] != b"TLEN":
        return {}
    pos += 4
    tlens = list(struct.unpack_from(f"{endian}{num_types}H", payload, pos))
    pos = _align4(pos + 2 * num_types)

    # STRC section
    if payload[pos : pos + 4] != b"STRC":
        return {}
    pos += 4
    num_structs = struct.unpack_from(f"{endian}I", payload, pos)[0]
    pos += 4

    structs_map: dict[int, tuple[str, list[tuple[str, str, int]]]] = {}
    for s_idx in range(num_structs):
        if pos + 4 > len(payload):
            break
        type_idx, field_count = struct.unpack_from(f"{endian}HH", payload, pos)
        pos += 4
        s_name = types[type_idx] if type_idx < len(types) else f"struct_{s_idx}"
        fields_list: list[tuple[str, str, int]] = []
        offset = 0
        for _ in range(field_count):
            if pos + 4 > len(payload):
                break
            ft_idx, fn_idx = struct.unpack_from(f"{endian}HH", payload, pos)
            pos += 4
            ft_name = types[ft_idx] if ft_idx < len(types) else "unknown"
            fn_name = names[fn_idx] if fn_idx < len(names) else "field"
            fsize = tlens[ft_idx] if ft_idx < len(tlens) else 0
            # Handle pointers & fixed arrays in field name (e.g. `*next`, `name[66]`, `mat[4][4]`)
            if fn_name.startswith("*") or fn_name.startswith("(*"):
                # Pointer size inferred from `void*` or standard 8
                elem_size = 8
            else:
                elem_size = fsize
            arr_mult = 1
            for m in re.findall(r"\[(\d+)\]", fn_name):
                arr_mult *= int(m)
            clean_fn = fn_name.lstrip("*").split("[", 1)[0]
            fields_list.append((clean_fn, ft_name, offset))
            offset += elem_size * arr_mult
        structs_map[s_idx] = (s_name, fields_list)

    return structs_map


def _extract_id_name(payload: bytes, ptr_size: int) -> str | None:
    """
    Every Blender ID datablock (OB, ME, MA, IM, GR, NT, SC, TX) starts with `ID`:
      void *next, *prev; struct ID *newid; struct Library *lib; (in older/newer versions)
      char name[66] starting with 2-char prefix e.g. 'OBCube', 'MECube', 'MAMaterial'.
    We safely search the first 96 bytes for the canonical 2-letter ID prefix pattern.
    """
    window = payload[:128]
    match = re.search(
        rb"(?:OB|ME|MA|IM|GR|NT|SC|TX|CA|LA|AR)([A-Za-z0-9_ .:-]{1,62})\x00",
        window,
    )
    if match:
        return match.group(1).decode("utf-8", errors="ignore").strip()
    # Fallback offset after 2 pointers (next, prev) + 2 pointers (newid, lib) or 2 pointers
    for candidate_off in (2 * ptr_size, 4 * ptr_size, 3 * ptr_size):
        if candidate_off + 4 < len(payload):
            raw = payload[candidate_off : candidate_off + 64].split(b"\x00", 1)[0]
            txt = raw.decode("utf-8", errors="ignore").strip()
            if len(txt) >= 3 and txt[:2].isupper() and txt[2:].isprintable():
                return txt[2:]
    return None


def _scan_ai_hints_in_strings(strings: list[str], source_label: str) -> list[str]:
    hits: list[str] = []
    for s in strings:
        low = s.lower()
        for token, label in _AI_3D_GENERATOR_TOKENS:
            if token in low:
                msg = f"{source_label} '{s}' matches known AI 3D generator naming pattern '{label}'"
                if msg not in hits:
                    hits.append(msg)
    return hits


def inspect_blend_file(file_path: Path, *, max_packed_textures: int = 20) -> BlendInspectionSummary:
    """
    Strictly read-only binary parser for Blender `.blend` files.
    - NEVER invokes Blender binary or executes any embedded `.blend` Python scripts (`TX` blocks).
    - Extracts version, BHead block inventory, SDNA struct definitions, object/mesh/material/
      collection/node-tree names, modifier types, vertex/edge/face counts (via SDNA when present),
      external texture path references, and packed raster textures.
    """
    data, is_compressed, comp_type = _read_blend_raw_bytes(file_path)
    if len(data) < 12 or not data.startswith(b"BLENDER"):
        raise ValueError("Invalid Blender file: missing 'BLENDER' header signature.")

    ptr_char = chr(data[7])
    endian_char = chr(data[8])
    ver_raw = data[9:12].decode("ascii", errors="ignore")
    if ptr_char == "_":
        ptr_size = 4
    elif ptr_char == "-":
        ptr_size = 8
    else:
        raise ValueError(f"Unsupported Blender pointer marker '{ptr_char}'.")

    if endian_char == "v":
        endian = "<"
        endian_label = "little"
    elif endian_char == "V":
        endian = ">"
        endian_label = "big"
    else:
        raise ValueError(f"Unsupported Blender endianness marker '{endian_char}'.")

    version_str = (
        f"{int(ver_raw[0])}.{int(ver_raw[1:])}"
        if len(ver_raw) == 3 and ver_raw.isdigit()
        else ver_raw
    )

    header_fmt = f"{endian}4sI{'I' if ptr_size == 4 else 'Q'}II"
    header_size = struct.calcsize(header_fmt)

    # First pass: collect BHeads and locate DNA1 block
    blocks: list[tuple[str, int, int, int, int, int]] = []  # (code, size, old_ptr, sdna_idx, count, payload_start)
    dna_payload: bytes | None = None
    offset = 12
    data_len = len(data)

    while offset + header_size <= data_len:
        code_raw, block_size, old_ptr, sdna_idx, count = struct.unpack_from(header_fmt, data, offset)
        code = code_raw.rstrip(b"\x00").decode("ascii", errors="ignore")
        payload_start = offset + header_size
        payload_end = payload_start + block_size
        if payload_end > data_len:
            break
        blocks.append((code, block_size, old_ptr, sdna_idx, count, payload_start))
        if code == "DNA1":
            dna_payload = data[payload_start:payload_end]
        if code == "ENDB":
            break
        offset = payload_end

    sdna_structs = _parse_sdna(dna_payload, endian) if dna_payload else {}

    summary = BlendInspectionSummary(
        blender_version=version_str,
        pointer_size=ptr_size,
        endianness=endian_label,
        is_compressed=is_compressed,
        compression_type=comp_type,
        sdna_parsed=bool(sdna_structs),
    )

    object_data_ptrs: list[int] = []
    packed_idx = 0
    seen_obj_names: set[str] = set()

    for code, block_size, _old_ptr, sdna_idx, count, pstart in blocks:
        summary.block_counts[code] = summary.block_counts.get(code, 0) + 1
        payload = data[pstart : pstart + block_size]
        struct_name, fields_list = sdna_structs.get(sdna_idx, ("", []))
        field_offsets = {fn: off for fn, _ft, off in fields_list}

        # Modifier detection via SDNA struct name
        for mod_struct, mod_label in _KNOWN_MODIFIER_TOKENS:
            if struct_name == mod_struct:
                if mod_label not in summary.detected_modifiers:
                    summary.detected_modifiers.append(mod_label)
                if mod_struct == "NodesModifierData":
                    summary.has_geometry_nodes = True

        # ID datablock names
        if code in ("SC", "OB", "ME", "GR", "CO", "MA", "IM", "NT", "TX"):
            id_name = _extract_id_name(payload, ptr_size)
            if code == "SC" and id_name:
                summary.scene_names.append(id_name)
            elif code == "OB":
                name_val = id_name or f"Object_{len(summary.object_names) + 1}"
                if name_val in seen_obj_names and name_val not in summary.duplicate_object_names:
                    summary.duplicate_object_names.append(name_val)
                seen_obj_names.add(name_val)
                summary.object_names.append(name_val)
                # Track mesh/data pointer for instancing/reuse analysis if SDNA available
                if "data" in field_offsets:
                    doff = field_offsets["data"]
                    ptr_fmt = f"{endian}{'I' if ptr_size == 4 else 'Q'}"
                    if doff + ptr_size <= len(payload):
                        dptr = struct.unpack_from(ptr_fmt, payload, doff)[0]
                        if dptr:
                            object_data_ptrs.append(dptr)
            elif code == "ME":
                m_name = id_name or f"Mesh_{len(summary.mesh_names) + 1}"
                summary.mesh_names.append(m_name)
                m_info: dict[str, Any] = {"name": m_name}
                for key, field_candidates in (
                    ("vertices", ("totvert", "verts_num")),
                    ("edges", ("totedge", "edges_num")),
                    ("faces", ("totpoly", "faces_num", "totface")),
                    ("loops", ("totloop", "corners_num")),
                ):
                    for cand in field_candidates:
                        if cand in field_offsets:
                            off = field_offsets[cand]
                            if off + 4 <= len(payload):
                                val = struct.unpack_from(f"{endian}i", payload, off)[0]
                                if 0 <= val < 100_000_000:
                                    m_info[key] = val
                                    break
                summary.total_vertices += int(m_info.get("vertices", 0))
                summary.total_edges += int(m_info.get("edges", 0))
                summary.total_faces += int(m_info.get("faces", 0))
                summary.mesh_stats.append(m_info)
            elif code in ("GR", "CO") and id_name:
                summary.collection_names.append(id_name)
            elif code == "MA" and id_name:
                summary.material_names.append(id_name)
            elif code == "NT" and id_name:
                summary.node_tree_names.append(id_name)
                if "geometry" in id_name.lower():
                    summary.has_geometry_nodes = True
            elif code == "TX" and id_name:
                # Strictly recorded read-only; NEVER executed!
                summary.embedded_script_names.append(id_name)
            elif code == "IM":
                if id_name:
                    summary.image_names.append(id_name)
                # Inspect external texture file paths in Image datablock safely
                for path_match in re.finditer(
                    rb"((?://|\./|[A-Za-z]:\\|/)[^\x00\r\n]{2,180}\.(?:png|jpe?g|webp|tiff?|tga|exr|bmp|hdr))",
                    payload,
                    re.IGNORECASE,
                ):
                    ref = path_match.group(1).decode("utf-8", errors="ignore").strip()
                    if ref and ref not in summary.external_texture_paths:
                        summary.external_texture_paths.append(ref)

        # Packed raster image textures inside DATA blocks
        if code == "DATA" and block_size >= 16 and len(summary.packed_textures) < max_packed_textures:
            if (
                payload.startswith(b"\x89PNG\r\n\x1a\n")
                or payload.startswith(b"\xff\xd8\xff")
                or (payload.startswith(b"RIFF") and payload[8:12] == b"WEBP")
                or payload.startswith((b"II*\x00", b"MM\x00*", b"GIF87a", b"GIF89a"))
            ):
                packed_idx += 1
                summary.packed_textures.append((f"blend:packed_texture_{packed_idx}", payload))

        # Check modifier tokens in raw DATA blocks when SDNA doesn't expose full modifier structs
        if code == "DATA" and not struct_name and block_size < 4096:
            for mod_struct, mod_label in _KNOWN_MODIFIER_TOKENS:
                short = mod_label.split()[0].encode("ascii")
                if mod_struct.encode("ascii") in payload:
                    if mod_label not in summary.detected_modifiers:
                        summary.detected_modifiers.append(mod_label)
                    if mod_struct == "NodesModifierData":
                        summary.has_geometry_nodes = True
                    _ = short

    # Compute mesh instancing / reuse count
    if object_data_ptrs:
        summary.mesh_reuse_count = len(object_data_ptrs) - len(set(object_data_ptrs))

    # Scan names & texture paths for known AI 3D generator naming signatures
    summary.ai_provenance_hints.extend(
        _scan_ai_hints_in_strings(summary.object_names, "Blender Object")
    )
    summary.ai_provenance_hints.extend(
        _scan_ai_hints_in_strings(summary.mesh_names, "Blender Mesh")
    )
    summary.ai_provenance_hints.extend(
        _scan_ai_hints_in_strings(summary.material_names, "Blender Material")
    )
    summary.ai_provenance_hints.extend(
        _scan_ai_hints_in_strings(summary.external_texture_paths, "External Texture Path")
    )

    if summary.embedded_script_names:
        summary.notes.append(
            f"Detected {len(summary.embedded_script_names)} embedded Blender text/script block(s) "
            f"({', '.join(summary.embedded_script_names[:5])}); inspected strictly read-only and NEVER executed."
        )
    if not summary.sdna_parsed:
        summary.notes.append(
            "No DNA1 (SDNA) struct schema block found; detailed per-mesh vertex/modifier fields "
            "were limited to BHead block-level inspection."
        )

    return summary
