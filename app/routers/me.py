import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response

from ..config import get_settings
from ..credentials import (
    REVIEWER_CERT_THRESHOLD,
    REVIEWER_LADDER_ACCURACY,
    REVIEWER_LADDER_VERIFIED,
    VALIDATOR_CERT_THRESHOLD,
    make_certificate_code,
)
from ..db import get_conn
from ..deps import current_user
from ..schemas import (
    BalanceOut,
    CertificateTrackOut,
    CredentialsOut,
    MethodIn,
    MethodOut,
    ReviewerApplicationIn,
    ReviewerApplicationOut,
    ReviewerLadderOut,
    UserOut,
)

router = APIRouter(prefix="/me", tags=["me"])
MAX_METHODS = 5


@router.get("", response_model=UserOut)
def me(user: dict = Depends(current_user)):
    return user


@router.get("/balance", response_model=BalanceOut)
def balance(user: dict = Depends(current_user), conn: psycopg.Connection = Depends(get_conn)):
    query = """
        with rs_cfg as (
            select coalesce(min_cashout_ugx, 5000) as min_cashout_ugx
            from (select min_cashout_ugx from reward_settings limit 1) sub
            union all
            select 5000 as min_cashout_ugx
            limit 1
        ),
        stats as (
            select
                coalesce(sum(s.reward_ugx) filter (where s.verified = true), 0)::int as total_earned_ugx,
                coalesce(sum(s.reward_ugx) filter (where s.verified = true and s.payout_id is null), 0)::int as available_ugx,
                coalesce(sum(s.reward_ugx) filter (where po.status = 'pending'), 0)::int as pending_ugx,
                coalesce(sum(s.reward_ugx) filter (where po.status = 'paid'), 0)::int as paid_out_ugx,
                count(s.id) filter (where s.validated_by is not null)::int as validated_count,
                count(s.id) filter (where s.verified = true)::int as verified_count,
                count(s.id) filter (where s.validated_by is not null and s.verified = false)::int as pending_review_count,
                coalesce(sum(s.reward_ugx) filter (where s.validated_by is not null and s.verified = false), 0)::int as pending_review_ugx
            from sentences s
            left join payouts po on po.id = s.payout_id
            where s.validated_by = %(uid)s
        )
        select
            coalesce(stats.total_earned_ugx, 0) as total_earned_ugx,
            coalesce(stats.available_ugx, 0) as available_ugx,
            coalesce(stats.pending_ugx, 0) as pending_ugx,
            coalesce(stats.paid_out_ugx, 0) as paid_out_ugx,
            coalesce(stats.validated_count, 0) as validated_count,
            coalesce(stats.verified_count, 0) as verified_count,
            coalesce(stats.pending_review_count, 0) as pending_review_count,
            coalesce(stats.pending_review_ugx, 0) as pending_review_ugx,
            rs_cfg.min_cashout_ugx
        from rs_cfg
        cross join stats
    """
    try:
        row = conn.execute(query, {"uid": user["id"]}).fetchone()
        if row:
            return row
    except Exception:
        pass

    return BalanceOut(
        total_earned_ugx=0,
        available_ugx=0,
        pending_ugx=0,
        paid_out_ugx=0,
        validated_count=0,
        verified_count=0,
        pending_review_count=0,
        pending_review_ugx=0,
        min_cashout_ugx=5000,
    )


_METHOD_COLS = "id, provider, phone_number, account_name, is_default"


@router.get("/payment-methods", response_model=list[MethodOut])
def list_methods(user: dict = Depends(current_user), conn: psycopg.Connection = Depends(get_conn)):
    try:
        return conn.execute(
            f"select {_METHOD_COLS} from payment_methods where user_id = %s and deleted_at is null order by created_at",
            (user["id"],),
        ).fetchall()
    except psycopg.errors.UndefinedTable:
        return []


@router.post("/payment-methods", response_model=MethodOut, status_code=201)
def add_method(body: MethodIn, user: dict = Depends(current_user), conn: psycopg.Connection = Depends(get_conn)):
    conn.execute("select id from profiles where id = %s for update", (user["id"],))   # serialise concurrent adds
    count = conn.execute("select count(*) as n from payment_methods where user_id = %s and deleted_at is null", (user["id"],)).fetchone()["n"]
    if count >= MAX_METHODS:
        raise HTTPException(400, f"You can save up to {MAX_METHODS} mobile money accounts. Remove one first.")
    try:
        return conn.execute(
            f"""insert into payment_methods (user_id, provider, phone_number, account_name, is_default)
                values (%s, %s, %s, %s, %s) returning {_METHOD_COLS}""",
            (user["id"], body.provider, body.phone_number, body.account_name, count == 0)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "That number is already saved on your account.")


@router.delete("/payment-methods/{method_id}", status_code=204)
def delete_method(method_id: str, user: dict = Depends(current_user), conn: psycopg.Connection = Depends(get_conn)):
    try:
        row = conn.execute(
            "update payment_methods set deleted_at = now(), is_default = false "
            "where id = %s and user_id = %s and deleted_at is null returning is_default", (method_id, user["id"])).fetchone()
    except psycopg.errors.InvalidTextRepresentation:
        row = None
    if row is None:
        raise HTTPException(404, "Mobile money account not found.")
    # keep exactly one default: promote the oldest remaining account if none is left
    conn.execute(
        "with oldest as (select id from payment_methods where user_id = %s and deleted_at is null order by created_at limit 1) "
        "update payment_methods set is_default = true from oldest "
        "where payment_methods.id = oldest.id and not exists (select 1 from payment_methods where user_id = %s and is_default = true and deleted_at is null)",
        (user["id"], user["id"]))
    return Response(status_code=204)


def _fetch_user_contribution_stats(conn: psycopg.Connection, user_id) -> dict:
    row = conn.execute(
        """select count(*) filter (where validated_by = %(uid)s)::int as validated_count,
                  count(*) filter (where validated_by = %(uid)s and verified = true)::int as verified_count,
                  max(coalesce(verified_at, validated_at)) filter (where validated_by = %(uid)s and verified = true) as latest_validated_verified_at,
                  count(*) filter (where verified_by = %(uid)s and verified = true)::int as reviewed_count,
                  max(verified_at) filter (where verified_by = %(uid)s and verified = true) as latest_reviewed_at
             from sentences
            where validated_by = %(uid)s or verified_by = %(uid)s""",
        {"uid": user_id},
    ).fetchone()
    validated = int(row["validated_count"]) if row else 0
    verified = int(row["verified_count"]) if row else 0
    reviewed = int(row["reviewed_count"]) if row else 0
    accuracy = round(100.0 * verified / validated, 1) if validated > 0 else 0.0
    return {
        "validated_count": validated,
        "verified_count": verified,
        "reviewed_count": reviewed,
        "accuracy_rate": accuracy,
        "latest_validated_verified_at": row["latest_validated_verified_at"] if row else None,
        "latest_reviewed_at": row["latest_reviewed_at"] if row else None,
    }


@router.get("/credentials", response_model=CredentialsOut)
def get_credentials(user: dict = Depends(current_user), conn: psycopg.Connection = Depends(get_conn)):
    """Return the signed-in user's reviewer qualification progress and verifiable certificates."""
    stats = _fetch_user_contribution_stats(conn, user["id"])
    secret = get_settings().jwt_secret

    pending_ticket_id = None
    try:
        pending = conn.execute(
            """select id from support_tickets
                where author_id = %s and category = 'role_request' and status in ('open', 'in_progress')
                order by created_at desc
                limit 1""",
            (user["id"],),
        ).fetchone()
        if pending:
            pending_ticket_id = pending["id"]
    except psycopg.errors.UndefinedTable:
        pending_ticket_id = None

    is_eligible = (
        stats["verified_count"] >= REVIEWER_LADDER_VERIFIED
        and stats["accuracy_rate"] >= REVIEWER_LADDER_ACCURACY
    )

    val_unlocked = stats["verified_count"] >= VALIDATOR_CERT_THRESHOLD
    rev_unlocked = stats["reviewed_count"] >= REVIEWER_CERT_THRESHOLD

    certificates = [
        CertificateTrackOut(
            tier="validator",
            title="Clinical AI Luganda Translation Validator",
            description=f"Awarded after {VALIDATOR_CERT_THRESHOLD} clinician-verified Luganda medical translations.",
            threshold=VALIDATOR_CERT_THRESHOLD,
            current_count=stats["verified_count"],
            progress_pct=min(100.0, round(100.0 * stats["verified_count"] / VALIDATOR_CERT_THRESHOLD, 1)),
            unlocked=val_unlocked,
            code=make_certificate_code(user["id"], "validator", secret) if val_unlocked else None,
            issued_at=stats["latest_validated_verified_at"] if val_unlocked else None,
        ),
        CertificateTrackOut(
            tier="reviewer",
            title="Clinical AI Luganda Medical & Linguistic Reviewer",
            description=f"Awarded after {REVIEWER_CERT_THRESHOLD} completed clinical & linguistic verification reviews.",
            threshold=REVIEWER_CERT_THRESHOLD,
            current_count=stats["reviewed_count"],
            progress_pct=min(100.0, round(100.0 * stats["reviewed_count"] / REVIEWER_CERT_THRESHOLD, 1)),
            unlocked=rev_unlocked,
            code=make_certificate_code(user["id"], "reviewer", secret) if rev_unlocked else None,
            issued_at=stats["latest_reviewed_at"] if rev_unlocked else None,
        ),
    ]

    return CredentialsOut(
        user_id=user["id"],
        full_name=user["full_name"],
        role=user["role"],
        validated_count=stats["validated_count"],
        verified_count=stats["verified_count"],
        reviewed_count=stats["reviewed_count"],
        accuracy_rate=stats["accuracy_rate"],
        reviewer_ladder=ReviewerLadderOut(
            min_verified=REVIEWER_LADDER_VERIFIED,
            min_accuracy=REVIEWER_LADDER_ACCURACY,
            current_verified=stats["verified_count"],
            current_accuracy=stats["accuracy_rate"],
            is_eligible=is_eligible,
            has_pending_application=pending_ticket_id is not None,
            pending_ticket_id=pending_ticket_id,
        ),
        certificates=certificates,
    )


@router.post("/reviewer-apply", response_model=ReviewerApplicationOut, status_code=201)
def apply_for_reviewer(
    body: ReviewerApplicationIn,
    user: dict = Depends(current_user),
    conn: psycopg.Connection = Depends(get_conn),
):
    """Self-serve reviewer qualification application routed into admin support_tickets."""
    if user["role"] in ("reviewer", "admin"):
        raise HTTPException(400, "Your account already has reviewer access.")

    stats = _fetch_user_contribution_stats(conn, user["id"])
    cleaned_answers = [a.strip() for a in body.diagnostic_answers if a and a.strip()]

    if body.pathway == "fast_track":
        if stats["verified_count"] < REVIEWER_LADDER_VERIFIED or stats["accuracy_rate"] < REVIEWER_LADDER_ACCURACY:
            raise HTTPException(
                400,
                f"Fast-track reviewer eligibility requires at least {REVIEWER_LADDER_VERIFIED} verified translations with {int(REVIEWER_LADDER_ACCURACY)}%+ accuracy, or apply via the diagnostic check.",
            )
    else:
        if len(cleaned_answers) < 3:
            raise HTTPException(422, "Please complete all 3 clinical Luganda diagnostic translations.")

    pathway_label = "Fast-Track Ladder" if body.pathway == "fast_track" else "Diagnostic Check"
    subject = f"Reviewer Application ({pathway_label}) — {body.background.strip()}"[:200]

    lines = [
        f"Pathway: {pathway_label}",
        f"Background / Role: {body.background.strip()}",
        f"Platform Stats: {stats['verified_count']} verified / {stats['validated_count']} validated ({stats['accuracy_rate']}% accuracy)",
    ]
    if cleaned_answers:
        lines.append("")
        lines.append("Clinical Luganda Diagnostic Answers:")
        for idx, ans in enumerate(cleaned_answers, start=1):
            lines.append(f"{idx}. {ans}")
    if body.notes and body.notes.strip():
        lines.append("")
        lines.append(f"Additional Notes: {body.notes.strip()}")
    message_text = "\n".join(lines)[:5000]

    try:
        existing = conn.execute(
            """select id from support_tickets
                where author_id = %s and category = 'role_request' and status in ('open', 'in_progress')
                limit 1""",
            (user["id"],),
        ).fetchone()
        if existing is not None:
            raise HTTPException(409, "You already have a pending reviewer application under review. Track it in Inquiries.")

        ticket = conn.execute(
            """insert into support_tickets (author_id, category, target_role, subject, status)
               values (%s, 'role_request', 'admin', %s, 'open')
               returning id, status""",
            (user["id"], subject),
        ).fetchone()

        conn.execute(
            """insert into ticket_messages (ticket_id, sender_id, message)
               values (%s, %s, %s)""",
            (ticket["id"], user["id"], message_text),
        )
    except psycopg.errors.UndefinedTable:
        raise HTTPException(
            503,
            "Support tickets database tables have not been created yet in Supabase. Please run migrations/create_support_tickets_tables.sql.",
        )

    return ReviewerApplicationOut(
        ticket_id=ticket["id"],
        status=ticket["status"],
        pathway=body.pathway,
        message="Your reviewer application has been submitted! Track its status in Inquiries — no WhatsApp or email required.",
    )
