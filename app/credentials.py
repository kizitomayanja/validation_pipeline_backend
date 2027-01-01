"""Tamper-proof certificate codes, credential thresholds, and PII masking helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import uuid
from typing import Literal

CertificateTier = Literal["validator", "reviewer"]

VALIDATION_TARGET = 10_000
VALIDATOR_CERT_THRESHOLD = 50
REVIEWER_CERT_THRESHOLD = 100
REVIEWER_LADDER_VERIFIED = 30
REVIEWER_LADDER_ACCURACY = 90.0

_CERT_RE = re.compile(r"^EKY-([VR])-([A-Za-z0-9_-]{22})-([A-Fa-f0-9]{8})$")


def mask_person_name(name: str | None) -> str:
    """Mask a person's full name for public display (e.g., 'Amina Nabukeera' -> 'A*** N.')."""
    parts = [p for p in (name or "").strip().split() if p]
    if not parts:
        return "Contributor"
    if len(parts) == 1:
        return f"{parts[0][0].upper()}***"
    initials = [f"{p[0].upper()}." for p in parts[1:]]
    return f"{parts[0][0].upper()}*** {' '.join(initials)}"


def mask_provider_reference(ref: str | None) -> str | None:
    """Show only the last 4 characters of a real mobile money transaction ID.

    Filters out free-text notes (e.g., 'manual payment') that contain whitespace or no digits.
    """
    cleaned = (ref or "").strip()
    if len(cleaned) < 4:
        return None
    if any(ch.isspace() for ch in cleaned) or not any(ch.isdigit() for ch in cleaned):
        return None
    return f"••••{cleaned[-4:]}"


def make_certificate_code(user_id: uuid.UUID, tier: CertificateTier, secret: str) -> str:
    """Generate an HMAC-SHA256 signed certificate code for a user and credential tier."""
    prefix = "V" if tier == "validator" else "R"
    uid_b64 = base64.urlsafe_b64encode(user_id.bytes).decode("ascii").rstrip("=")
    payload = f"EKY-{prefix}-{uid_b64}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:8].upper()
    return f"{payload}-{sig}"


def parse_certificate_code(code: str, secret: str) -> tuple[uuid.UUID, CertificateTier] | None:
    """Validate and decode a signed certificate code, returning (user_id, tier) or None."""
    cleaned = (code or "").strip()
    match = _CERT_RE.fullmatch(cleaned)
    if not match:
        return None
    prefix, uid_b64, sig = match.groups()
    payload = f"EKY-{prefix}-{uid_b64}"
    expected = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:8].upper()
    if not hmac.compare_digest(expected, sig.upper()):
        return None
    try:
        raw = base64.urlsafe_b64decode(uid_b64 + "==")
        if len(raw) != 16:
            return None
        uid = uuid.UUID(bytes=raw)
    except Exception:
        return None
    tier: CertificateTier = "validator" if prefix == "V" else "reviewer"
    return uid, tier
