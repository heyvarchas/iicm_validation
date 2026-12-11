from dataclasses import dataclass, field
import re
from typing import Any

# Recognised IPTC NewsCodes / C2PA DigitalSourceType URIs indicating generative AI
IPTC_AI_SOURCE_TYPES: dict[str, str] = {
    "trainedalgorithmicmedia": "IPTC trainedAlgorithmicMedia (generative AI trained model output)",
    "compositewithtrainedalgorithmicmedia": (
        "IPTC compositeWithTrainedAlgorithmicMedia (composite containing generative AI elements)"
    ),
    "algorithmicmedia": "IPTC algorithmicMedia (algorithmically generated content)",
}

# Known generative AI assertion/generator markers inside C2PA/JUMBF or XMP manifests
_C2PA_AI_GENERATORS: tuple[tuple[str, str], ...] = (
    ("adobe firefly", "Adobe Firefly"),
    ("dall-e", "OpenAI DALL-E"),
    ("chatgpt", "OpenAI ChatGPT / GPT Image"),
    ("openai", "OpenAI"),
    ("midjourney", "Midjourney"),
    ("stable diffusion", "Stable Diffusion"),
    ("stability ai", "Stability AI"),
    ("ideogram", "Ideogram"),
    ("google imagen", "Google Imagen"),
    ("imagen", "Imagen"),
    ("bing image creator", "Microsoft Bing Image Creator"),
    ("microsoft designer", "Microsoft Designer"),
    ("runway", "Runway"),
    ("sora", "OpenAI Sora"),
    ("kling", "Kling AI"),
    ("pika", "Pika"),
    ("luma dream machine", "Luma Dream Machine"),
    ("leonardo.ai", "Leonardo.Ai"),
    ("flux", "Black Forest Labs FLUX"),
)

_C2PA_CLAIM_GENERATOR_RE = re.compile(
    rb"claim_generator[^\x00-\x1f]{0,12}([A-Za-z0-9 _./:+()-]{3,80})",
    re.IGNORECASE,
)


@dataclass
class ProvenanceInspectionResult:
    """Result of read-only C2PA / JUMBF / IPTC DigitalSourceType provenance scanning."""

    c2pa_manifest_present: bool = False
    c2pa_signature_verified: bool = False  # Cryptographic X.509 validation requires c2pa-python/trust list
    c2pa_claim_generators: list[str] = field(default_factory=list)
    c2pa_ai_assertions: list[str] = field(default_factory=list)
    iptc_digital_source_types: list[str] = field(default_factory=list)
    detected_ai_generators: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    raw_summary: dict[str, Any] = field(default_factory=dict)

    @property
    def has_direct_ai_provenance(self) -> bool:
        return bool(self.c2pa_ai_assertions or self.iptc_digital_source_types)


def inspect_c2pa_and_iptc_bytes(raw_bytes: bytes, *, max_scan_bytes: int = 8 * 1024 * 1024) -> ProvenanceInspectionResult:
    """
    Read-only binary & XML scan for C2PA / JUMBF boxes (`jumb`, `c2pa`, `c2pa.actions`,
    `c2pa.assertions`) and IPTC `DigitalSourceType` declarations.

    Limitation: Structural box scanning detects embedded C2PA/JUMBF manifests and
    assertions without executing any external code, but does NOT perform X.509
    certificate chain cryptographic verification (which requires `c2pa-python` and an
    updated trust list). This limitation is explicitly disclosed in `notes`.
    """
    result = ProvenanceInspectionResult()
    if not raw_bytes:
        return result

    # Scan head and tail windows (C2PA boxes can appear in APP11/JUMBF near start or end)
    if len(raw_bytes) <= max_scan_bytes:
        sample = raw_bytes
    else:
        half = max_scan_bytes // 2
        sample = raw_bytes[:half] + raw_bytes[-half:]

    lower_sample = sample.lower()

    # 1. Detect JUMBF / C2PA box markers
    has_jumb = b"jumb" in sample
    has_c2pa_marker = (
        b"c2pa" in lower_sample
        and (
            b"c2pa.actions" in lower_sample
            or b"c2pa.assertions" in lower_sample
            or b"c2pa.claim" in lower_sample
            or b"urn:uuid:c2pa" in lower_sample
            or (has_jumb and b"c2pa" in lower_sample)
        )
    )
    if has_c2pa_marker:
        result.c2pa_manifest_present = True
        result.c2pa_signature_verified = False
        result.notes.append(
            "Embedded C2PA/JUMBF provenance container markers detected via read-only structural scan. "
            "Cryptographic X.509 signature validation is not performed locally (requires c2pa trust store); "
            "embedded metadata should be corroborated by human reviewers."
        )

        # Extract printable claim_generator hints
        for match in _C2PA_CLAIM_GENERATOR_RE.finditer(sample):
            gen_txt = match.group(1).decode("utf-8", errors="ignore").strip(" \x00:;\"'")
            if len(gen_txt) >= 3 and gen_txt not in result.c2pa_claim_generators:
                result.c2pa_claim_generators.append(gen_txt)

        # Check for c2pa.created / generative AI action assertions
        for token, label in _C2PA_AI_GENERATORS:
            if token.encode("utf-8") in lower_sample:
                if label not in result.detected_ai_generators:
                    result.detected_ai_generators.append(label)
                assertion_desc = f"C2PA manifest references generative AI tool '{label}'"
                if assertion_desc not in result.c2pa_ai_assertions:
                    result.c2pa_ai_assertions.append(assertion_desc)

    # 2. Detect IPTC DigitalSourceType URIs (embedded in XMP or C2PA JSON/CBOR)
    for key, description in IPTC_AI_SOURCE_TYPES.items():
        if key.encode("utf-8") in lower_sample:
            if description not in result.iptc_digital_source_types:
                result.iptc_digital_source_types.append(description)
            if has_c2pa_marker and description not in result.c2pa_ai_assertions:
                result.c2pa_ai_assertions.append(description)

    result.raw_summary = {
        "c2pa_manifest_present": result.c2pa_manifest_present,
        "c2pa_signature_verified": result.c2pa_signature_verified,
        "c2pa_claim_generators": result.c2pa_claim_generators,
        "c2pa_ai_assertions": result.c2pa_ai_assertions,
        "iptc_digital_source_types": result.iptc_digital_source_types,
        "detected_ai_generators": result.detected_ai_generators,
    }
    return result
