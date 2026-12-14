"""Small helpers for verifying downloaded artifacts before they are used.

Used by the kubectl installer (SHA256 of the binary against the published checksum for the
pinned version), the kubeconfig download (SHA256 of the file against a configured value), and
the trust CA commands (SHA256 fingerprint of a certificate's DER encoding).
"""

import hashlib
import ssl
from typing import Optional
from urllib.parse import urlparse


class IntegrityError(Exception):
    """Raised when a download or certificate fails an integrity or source check."""


def require_https(url: str) -> str:
    """Return `url` unchanged if it uses https with a host, otherwise raise IntegrityError."""
    parsed = urlparse(url or "")
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise IntegrityError(f"refusing non-https URL: {url!r}")
    return url


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_sha256(value: str) -> str:
    """Accept 'abcd...' or 'AB:CD:...' (colon-separated, as openssl prints) and return lowercase
    hex. Raises IntegrityError if the value is not a 64-character hex digest."""
    cleaned = (value or "").strip().replace(":", "").lower()
    if len(cleaned) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned):
        raise IntegrityError(f"not a SHA256 digest: {value!r}")
    return cleaned


def parse_published_sha256(text: str, expected_filename: Optional[str] = None) -> str:
    """Parse a published checksum file. Accepts a bare digest ('<hex>') or the coreutils format
    ('<hex>  <filename>'). If the file names an artifact and it does not match
    `expected_filename`, raise IntegrityError."""
    parts = (text or "").strip().split()
    if not parts:
        raise IntegrityError("published checksum file is empty")
    digest = normalize_sha256(parts[0])
    if expected_filename and len(parts) > 1:
        named = parts[-1].lstrip("*")
        if named != expected_filename:
            raise IntegrityError(
                f"checksum file names {named!r}, expected {expected_filename!r}"
            )
    return digest


def verify_sha256(data_sha256: str, expected_sha256: str, what: str) -> None:
    """Compare two digests; raise IntegrityError on mismatch (constant-time comparison)."""
    import hmac

    if not hmac.compare_digest(normalize_sha256(data_sha256), normalize_sha256(expected_sha256)):
        raise IntegrityError(
            f"SHA256 mismatch for {what}: expected {normalize_sha256(expected_sha256)}, "
            f"got {normalize_sha256(data_sha256)}"
        )


def pem_certificate_sha256(pem_text: str) -> str:
    """SHA256 fingerprint (lowercase hex) of the DER encoding of the first certificate in
    `pem_text`. Raises IntegrityError if the text is not a PEM certificate."""
    try:
        der = ssl.PEM_cert_to_DER_cert(pem_text)
    except (ValueError, TypeError) as exc:
        raise IntegrityError(f"not a PEM certificate: {exc}") from exc
    return sha256_bytes(der)


def format_fingerprint(hex_digest: str) -> str:
    """Render a lowercase hex digest as 'AA:BB:...' for display."""
    digest = normalize_sha256(hex_digest).upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))
