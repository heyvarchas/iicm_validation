from dataclasses import dataclass
import ipaddress
import re
from urllib.parse import urlparse

import httpx

_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"
)
_BLOCKED_HOSTS = frozenset({"localhost", "localhost.localdomain", "example.invalid"})


@dataclass(frozen=True)
class UrlValidationResult:
    """Result of validating a candidate URL returned by a search provider."""

    is_valid: bool
    normalized_url: str | None
    domain: str | None
    note: str


def validate_candidate_url(
    raw_url: str | None,
    *,
    verify_live: bool = False,
    timeout_seconds: float = 5.0,
) -> UrlValidationResult:
    """
    Strictly validate that a provider-returned URL is a usable public HTTP(S) URL.
    Rejects non-HTTP schemes, control characters/whitespace, missing TLDs, localhost,
    and private/loopback IP addresses.
    """
    if not raw_url or not isinstance(raw_url, str):
        return UrlValidationResult(False, None, None, "Empty or non-string URL.")

    cleaned = raw_url.strip()
    if not cleaned or len(cleaned) > 2048:
        return UrlValidationResult(False, None, None, "URL is empty or exceeds 2048 characters.")

    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return UrlValidationResult(False, None, None, "URL contains illegal whitespace or control characters.")

    try:
        parsed = urlparse(cleaned)
    except Exception:
        return UrlValidationResult(False, None, None, "URL could not be parsed.")

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return UrlValidationResult(
            False, None, None, f"Unsupported URL scheme '{scheme or 'none'}'; only http/https allowed."
        )

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return UrlValidationResult(False, None, None, "URL is missing a hostname.")

    if host in _BLOCKED_HOSTS:
        return UrlValidationResult(False, None, None, f"Blocked local/invalid host '{host}'.")

    # Reject private/loopback/link-local/reserved IP literals
    try:
        ip_obj = ipaddress.ip_address(host)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_multicast
            or ip_obj.is_unspecified
        ):
            return UrlValidationResult(False, None, None, f"Rejected non-public IP address '{host}'.")
    except ValueError:
        # Not an IP literal; validate public FQDN shape with valid TLD
        if not _HOSTNAME_RE.match(host):
            return UrlValidationResult(False, None, None, f"Invalid public domain hostname '{host}'.")

    if verify_live:
        try:
            with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
                resp = client.head(cleaned, headers={"User-Agent": "TSG-Submission-Validator/1.0"})
                if resp.status_code >= 400 and resp.status_code != 405:
                    return UrlValidationResult(
                        False,
                        None,
                        host,
                        f"Live URL verification returned HTTP {resp.status_code}.",
                    )
        except Exception as exc:
            return UrlValidationResult(
                False,
                None,
                host,
                f"Live URL verification failed: {exc.__class__.__name__}",
            )

    return UrlValidationResult(
        is_valid=True,
        normalized_url=cleaned,
        domain=host,
        note="Valid public HTTP(S) URL" + (" (live reachability verified)" if verify_live else " (syntax & host validated)"),
    )
