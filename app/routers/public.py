import psycopg
from fastapi import APIRouter, Depends, HTTPException

from ..config import get_settings
from ..credentials import (
    REVIEWER_CERT_THRESHOLD,
    VALIDATION_TARGET,
    VALIDATOR_CERT_THRESHOLD,
    mask_person_name,
    mask_provider_reference,
    parse_certificate_code,
)
from ..db import get_conn
from ..schemas import PublicCertificateOut, PublicPayoutItemOut, PublicStatsOut

router = APIRouter(prefix="/public", tags=["public"])


@router.get("/stats", response_model=PublicStatsOut)
def public_stats(conn: psycopg.Connection = Depends(get_conn)):
    """Read-only, strictly anonymized live metrics for the public landing page."""
    sentence_row = conn.execute(
        """select count(*)::int as total_sentences,
                  count(*) filter (where validated_by is not null)::int as validated_sentences,
                  count(*) filter (where verified = true)::int as verified_sentences
             from sentences"""
    ).fetchone() or {"total_sentences": 0, "validated_sentences": 0, "verified_sentences": 0}

    user_row = conn.execute(
        """select count(*) filter (where role = 'validator')::int as validators_count,
                  count(*) filter (where role = 'reviewer')::int as reviewers_count,
                  count(*)::int as contributors_count
             from profiles
            where is_active = true"""
    ).fetchone() or {"validators_count": 0, "reviewers_count": 0, "contributors_count": 0}

    rs_row = None
    try:
        rs_row = conn.execute("select min_cashout_ugx from reward_settings limit 1").fetchone()
    except psycopg.errors.UndefinedTable:
        rs_row = None
    min_cashout_ugx = int(rs_row["min_cashout_ugx"]) if (rs_row and rs_row["min_cashout_ugx"] is not None) else 5000

    total_paid_ugx = 0
    completed_payouts_count = 0
    recent_payouts: list[PublicPayoutItemOut] = []
    try:
        payout_agg = conn.execute(
            """select coalesce(sum(amount_ugx), 0)::int as total_paid_ugx,
                      count(*)::int as completed_payouts_count
                 from payouts
                where status = 'paid'"""
        ).fetchone()
        if payout_agg:
            total_paid_ugx = int(payout_agg["total_paid_ugx"])
            completed_payouts_count = int(payout_agg["completed_payouts_count"])

        rows = conn.execute(
            """select account_name, amount_ugx, provider,
                      coalesce(processed_at, requested_at) as paid_at,
                      provider_reference
                 from payouts
                where status = 'paid'
                order by coalesce(processed_at, requested_at) desc
                limit 5"""
        ).fetchall()
        for r in rows:
            recent_payouts.append(
                PublicPayoutItemOut(
                    masked_name=mask_person_name(r["account_name"]),
                    amount_ugx=int(r["amount_ugx"]),
                    provider=r["provider"],
                    paid_at=r["paid_at"],
                    masked_reference=mask_provider_reference(r["provider_reference"]),
                )
            )
    except psycopg.errors.UndefinedTable:
        pass

    validated_count = int(sentence_row["validated_sentences"])
    verified_count = int(sentence_row["verified_sentences"])
    validated_pct = min(100.0, round(100.0 * validated_count / VALIDATION_TARGET, 2))
    verified_pct = min(100.0, round(100.0 * verified_count / VALIDATION_TARGET, 2))

    return PublicStatsOut(
        target_sentences=VALIDATION_TARGET,
        total_sentences=int(sentence_row["total_sentences"]),
        validated_sentences=validated_count,
        verified_sentences=verified_count,
        validated_percentage=validated_pct,
        verified_percentage=verified_pct,
        contributors_count=int(user_row["contributors_count"]),
        validators_count=int(user_row["validators_count"]),
        reviewers_count=int(user_row["reviewers_count"]),
        total_paid_ugx=total_paid_ugx,
        completed_payouts_count=completed_payouts_count,
        min_cashout_ugx=min_cashout_ugx,
        recent_payouts=recent_payouts,
    )


@router.get("/certificates/{code}", response_model=PublicCertificateOut)
def verify_certificate(code: str, conn: psycopg.Connection = Depends(get_conn)):
    """Verify an HMAC-signed contributor certificate live against database counts."""
    parsed = parse_certificate_code(code, get_settings().jwt_secret)
    if parsed is None:
        raise HTTPException(404, "Certificate not found or invalid.")
    user_id, tier = parsed

    profile = conn.execute(
        "select id, full_name, role, is_active, created_at from profiles where id = %s",
        (user_id,),
    ).fetchone()
    if profile is None or not profile["is_active"]:
        raise HTTPException(404, "Certificate not found or invalid.")

    counts = conn.execute(
        """select count(*) filter (where validated_by = %(uid)s and verified = true)::int as verified_translations_count,
                  max(coalesce(verified_at, validated_at)) filter (where validated_by = %(uid)s and verified = true) as latest_validated_verified_at,
                  count(*) filter (where verified_by = %(uid)s and verified = true)::int as reviewed_sentences_count,
                  max(verified_at) filter (where verified_by = %(uid)s and verified = true) as latest_reviewed_at
             from sentences
            where validated_by = %(uid)s or verified_by = %(uid)s""",
        {"uid": user_id},
    ).fetchone()

    verified_translations = int(counts["verified_translations_count"]) if counts else 0
    reviewed_sentences = int(counts["reviewed_sentences_count"]) if counts else 0

    if tier == "validator":
        if verified_translations < VALIDATOR_CERT_THRESHOLD:
            raise HTTPException(404, "Certificate is not yet earned or no longer valid.")
        title = "Clinical AI Luganda Translation Validator"
        issued_at = (counts["latest_validated_verified_at"] if counts else None) or profile["created_at"]
    else:
        if reviewed_sentences < REVIEWER_CERT_THRESHOLD:
            raise HTTPException(404, "Certificate is not yet earned or no longer valid.")
        title = "Clinical AI Luganda Medical & Linguistic Reviewer"
        issued_at = (counts["latest_reviewed_at"] if counts else None) or profile["created_at"]

    return PublicCertificateOut(
        code=code.strip(),
        tier=tier,
        title=title,
        recipient_name=profile["full_name"],
        role=profile["role"],
        verified_translations_count=verified_translations,
        reviewed_sentences_count=reviewed_sentences,
        issued_at=issued_at,
        organization="Ekyama Clinical AI Initiative — Uganda",
        status="valid",
    )
