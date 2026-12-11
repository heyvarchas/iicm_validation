from dataclasses import dataclass, field
from pathlib import Path
import struct
from typing import Any

from app.processing.ai_assessment.metadata.inspector import (
    detect_ai_markers_in_text,
    extract_xmp_info,
)
from app.processing.ai_assessment.provenance.c2pa import inspect_c2pa_and_iptc_bytes

MAX_PSD_READ_BYTES = 120 * 1024 * 1024  # 120 MB safety cap

_ADJUSTMENT_KEYS = frozenset(
    {
        b"levl",
        b"curv",
        b"expA",
        b"vibA",
        b"hue ",
        b"hue2",
        b"blnc",
        b"blwh",
        b"phfl",
        b"mixr",
        b"clrL",
        b"nvrt",
        b"post",
        b"thrs",
        b"grdm",
        b"selc",
        b"brit",
        b"SoCo",
        b"GdFl",
        b"PtFl",
    }
)
_SMART_OBJECT_KEYS = frozenset({b"SoLd", b"PlLd", b"SoLE"})
_BLEND_MODE_NAMES = {
    b"norm": "Normal",
    b"mul ": "Multiply",
    b"scrn": "Screen",
    b"over": "Overlay",
    b"sLit": "Soft Light",
    b"hLit": "Hard Light",
    b"dark": "Darken",
    b"lite": "Lighten",
    b"diff": "Difference",
    b"pass": "Pass Through",
    b"colr": "Color",
    b"lum ": "Luminosity",
}


@dataclass
class PsdLayerInfo:
    index: int
    name: str
    blend_mode: str
    opacity: int
    visible: bool
    has_mask: bool
    layer_type: str  # raster | adjustment | smart_object | text | group
    bounds: tuple[int, int, int, int]  # top, left, bottom, right


@dataclass
class PsdInspectionSummary:
    version: int  # 1 = PSD, 2 = PSB
    width: int
    height: int
    channels: int
    bit_depth: int
    color_mode: int
    is_psb: bool = False
    is_flattened: bool = True
    layer_count: int = 0
    layers: list[PsdLayerInfo] = field(default_factory=list)
    adjustment_layer_count: int = 0
    smart_object_count: int = 0
    mask_count: int = 0
    text_layer_count: int = 0
    group_count: int = 0
    has_xmp: bool = False
    has_icc: bool = False
    has_exif: bool = False
    software_tags: list[str] = field(default_factory=list)
    ai_provenance_hints: list[str] = field(default_factory=list)
    c2pa_present: bool = False
    notes: list[str] = field(default_factory=list)


def inspect_psd_structure(file_path: Path) -> PsdInspectionSummary:
    """
    Strictly read-only binary PSD/PSB header, Image Resources (8BIM), and Layer & Mask
    Information section parser. Never executes scripts or modifies the file.
    """
    size = file_path.stat().st_size
    if size > MAX_PSD_READ_BYTES:
        raise ValueError("PSD file exceeds 120 MB safe inspection limit.")
    data = file_path.read_bytes()
    if len(data) < 26 or data[:4] != b"8BPS":
        raise ValueError("Invalid PSD/PSB file: missing '8BPS' header signature.")

    version, _res1, _res2, channels, height, width, bit_depth, color_mode = struct.unpack_from(
        ">HHIHIIHH", data, 4
    )
    if version not in (1, 2):
        raise ValueError(f"Unsupported PSD header version: {version}.")

    summary = PsdInspectionSummary(
        version=version,
        width=width,
        height=height,
        channels=channels,
        bit_depth=bit_depth,
        color_mode=color_mode,
        is_psb=(version == 2),
    )

    if summary.is_psb:
        summary.notes.append(
            "Photoshop Large Document Format (PSB, version 2) detected. Read-only layer & raster "
            "decoding for 64-bit PSB sections is not supported by the current adapter."
        )
        return summary

    # Scan raw bytes for XMP & C2PA provenance
    has_xmp, xmp_tools, xmp_ai_hits = extract_xmp_info(data)
    summary.has_xmp = has_xmp
    summary.software_tags.extend(xmp_tools)
    summary.ai_provenance_hints.extend(xmp_ai_hits)

    prov = inspect_c2pa_and_iptc_bytes(data)
    summary.c2pa_present = prov.c2pa_manifest_present
    for hit in prov.c2pa_ai_assertions + prov.iptc_digital_source_types:
        if hit not in summary.ai_provenance_hints:
            summary.ai_provenance_hints.append(hit)

    pos = 26
    data_len = len(data)

    # 1. Color Mode Data section
    if pos + 4 > data_len:
        return summary
    color_mode_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4 + color_mode_len
    if pos + 4 > data_len:
        return summary

    # 2. Image Resources section (8BIM blocks: ICC=1039, EXIF=1058, XMP=1060, VersionInfo=1057)
    res_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4
    res_end = min(data_len, pos + res_len)
    rpos = pos
    while rpos + 12 <= res_end:
        sig = data[rpos : rpos + 4]
        if sig != b"8BIM":
            break
        res_id = struct.unpack_from(">H", data, rpos + 4)[0]
        name_len = data[rpos + 6]
        # Pascal string padded to even length including length byte
        padded_name = name_len + 1
        if padded_name % 2 == 1:
            padded_name += 1
        rpos += 6 + padded_name
        if rpos + 4 > res_end:
            break
        block_size = struct.unpack_from(">I", data, rpos)[0]
        rpos += 4
        block_data = data[rpos : min(res_end, rpos + block_size)]
        if res_id == 1039:
            summary.has_icc = True
        elif res_id in (1058, 1059):
            summary.has_exif = True
        elif res_id == 1060:
            summary.has_xmp = True
        elif res_id == 1057 and len(block_data) >= 12:
            # Photoshop Version Info contains UTF-16BE writer/reader name
            try:
                decoded = block_data.decode("utf-16-be", errors="ignore")
                clean = "".join(ch for ch in decoded if ch.isprintable()).strip()
                if clean:
                    summary.software_tags.append(clean[:100])
                    for h in detect_ai_markers_in_text(clean, source_label="PSD VersionInfo"):
                        if h not in summary.ai_provenance_hints:
                            summary.ai_provenance_hints.append(h)
            except Exception:
                pass
        rpos += block_size + (block_size % 2)
    pos = res_end

    # 3. Layer and Mask Information section
    if pos + 4 > data_len:
        return summary
    lmi_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4
    if lmi_len == 0 or pos + 4 > data_len:
        summary.is_flattened = True
        summary.layer_count = 0
        return summary

    lmi_end = min(data_len, pos + lmi_len)
    layer_info_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4
    if layer_info_len == 0 or pos + 2 > lmi_end:
        summary.is_flattened = True
        return summary

    raw_layer_count = struct.unpack_from(">h", data, pos)[0]
    pos += 2
    layer_count = abs(raw_layer_count)
    summary.layer_count = layer_count
    summary.is_flattened = layer_count <= 1

    # Parse up to 200 layer records safely
    for idx in range(min(layer_count, 200)):
        if pos + 18 > lmi_end:
            break
        top, left, bottom, right, num_channels = struct.unpack_from(">iiiiH", data, pos)
        pos += 18
        if pos + num_channels * 6 + 16 > lmi_end:
            break
        pos += num_channels * 6

        blend_sig = data[pos : pos + 4]
        blend_key = data[pos + 4 : pos + 8]
        opacity = data[pos + 8]
        _clipping = data[pos + 9]
        flags = data[pos + 10]
        extra_len = struct.unpack_from(">I", data, pos + 12)[0]
        pos += 16
        if blend_sig != b"8BIM":
            break

        extra_end = min(lmi_end, pos + extra_len)
        epos = pos

        # Layer mask data
        has_mask = False
        if epos + 4 <= extra_end:
            mask_len = struct.unpack_from(">I", data, epos)[0]
            has_mask = mask_len > 0
            epos += 4 + mask_len

        # Layer blending ranges
        if epos + 4 <= extra_end:
            br_len = struct.unpack_from(">I", data, epos)[0]
            epos += 4 + br_len

        # Layer Pascal name (padded to multiple of 4 bytes)
        layer_name = f"Layer {idx + 1}"
        if epos < extra_end:
            nlen = data[epos]
            raw_name = data[epos + 1 : min(extra_end, epos + 1 + nlen)]
            decoded_name = raw_name.decode("latin-1", errors="ignore").strip()
            if decoded_name:
                layer_name = decoded_name
            padded = ((nlen + 1) + 3) & ~3
            epos += padded

        # Additional layer information blocks (adjustment, smart object, text, group, Unicode name)
        layer_type = "raster"
        while epos + 12 <= extra_end:
            asig = data[epos : epos + 4]
            if asig not in (b"8BIM", b"8B64"):
                break
            akey = data[epos + 4 : epos + 8]
            asize = struct.unpack_from(">I", data, epos + 8)[0]
            epos += 12
            adata = data[epos : min(extra_end, epos + asize)]
            if akey == b"luni" and len(adata) >= 4:
                ucount = struct.unpack_from(">I", adata, 0)[0]
                if 4 + ucount * 2 <= len(adata):
                    uname = adata[4 : 4 + ucount * 2].decode("utf-16-be", errors="ignore").rstrip("\x00").strip()
                    if uname:
                        layer_name = uname
            elif akey in _ADJUSTMENT_KEYS:
                layer_type = "adjustment"
            elif akey in _SMART_OBJECT_KEYS:
                layer_type = "smart_object"
            elif akey in (b"TySh", b"tySh"):
                layer_type = "text"
            elif akey in (b"lsct", b"lsdk"):
                layer_type = "group"
            epos += asize + (asize % 2)

        visible = not bool(flags & 0x02)
        blend_name = _BLEND_MODE_NAMES.get(blend_key, blend_key.decode("ascii", errors="ignore").strip() or "Normal")

        if has_mask:
            summary.mask_count += 1
        if layer_type == "adjustment":
            summary.adjustment_layer_count += 1
        elif layer_type == "smart_object":
            summary.smart_object_count += 1
        elif layer_type == "text":
            summary.text_layer_count += 1
        elif layer_type == "group":
            summary.group_count += 1

        # Scan layer names for generative AI tool layer hints (e.g. "Generative Fill" / "Firefly")
        for hit in detect_ai_markers_in_text(layer_name, source_label=f"PSD layer '{layer_name}'"):
            if hit not in summary.ai_provenance_hints:
                summary.ai_provenance_hints.append(hit)

        summary.layers.append(
            PsdLayerInfo(
                index=idx + 1,
                name=layer_name,
                blend_mode=blend_name,
                opacity=opacity,
                visible=visible,
                has_mask=has_mask,
                layer_type=layer_type,
                bounds=(top, left, bottom, right),
            )
        )
        pos = extra_end

    return summary
