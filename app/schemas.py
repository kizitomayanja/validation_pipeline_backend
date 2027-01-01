import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

Provider = Literal["mtn", "airtel"]
PayoutStatus = Literal["pending", "paid", "rejected", "cancelled"]
Role = Literal["validator", "reviewer", "admin"]


def normalise_phone(v: str) -> str:
    """07XXXXXXXX, 2567XXXXXXXX or +2567XXXXXXXX -> +256XXXXXXXXX (Ugandan mobile numbers)."""
    d = re.sub(r"[\s-]", "", v)
    if re.fullmatch(r"\+2567\d{8}", d):
        return d
    if re.fullmatch(r"2567\d{8}", d):
        return "+" + d
    if re.fullmatch(r"07\d{8}", d):
        return "+256" + d[1:]
    raise ValueError("Enter a valid Ugandan mobile number, like 0772 123456 or 0701 234567.")


class RegisterIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Enter your name.")
        return v


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str = Field(max_length=512)


class PasswordResetRequestIn(BaseModel):
    email: EmailStr


class PasswordResetConfirmIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=8, max_length=128)


class MessageOut(BaseModel):
    message: str


class TokensOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str


class BalanceOut(BaseModel):
    total_earned_ugx: int
    available_ugx: int
    pending_ugx: int
    paid_out_ugx: int
    validated_count: int
    verified_count: int = 0
    pending_review_count: int = 0
    pending_review_ugx: int = 0
    min_cashout_ugx: int


LengthTier = Literal["short", "medium", "long"]


class WorkOut(BaseModel):
    id: int
    noisy_english: str
    attempted: str
    difficulty: Literal["easy", "medium", "hard"]
    reward_ugx: int
    length_tier: LengthTier | None = None
    length_words: int | None = None


class DatasetProgressOut(BaseModel):
    total_sentences: int
    finished_sentences: int
    completion_percentage: float
    max_budget_ugx: int | None = None
    spent_budget_ugx: int = 0
    remaining_budget_ugx: int | None = None
    is_budget_exhausted: bool = False


class FinishedSentenceOut(BaseModel):
    id: int
    noisy_english: str
    attempted: str
    clean_lug: str
    validated_at: datetime


class SubmitIn(BaseModel):
    clean_lug: str = Field(max_length=2000)
    confirmed_unchanged: bool = False

    @field_validator("clean_lug")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("The translation can't be empty.")
        return v


class SubmitOut(BaseModel):
    reward_ugx: int


class MethodIn(BaseModel):
    provider: Provider
    phone_number: str
    account_name: str = Field(min_length=2, max_length=100)

    @field_validator("phone_number")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalise_phone(v)

    @field_validator("account_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Enter the name registered on that number.")
        return v


class MethodOut(BaseModel):
    id: uuid.UUID
    provider: Provider
    phone_number: str
    account_name: str
    is_default: bool


class PayoutIn(BaseModel):
    payment_method_id: uuid.UUID
    amount_ugx: int | None = Field(default=None, ge=1000)


class PayoutOut(BaseModel):
    id: uuid.UUID
    amount_ugx: int
    status: PayoutStatus
    requested_at: datetime
    provider: Provider
    phone_number: str
    account_name: str


class AdminPayoutOut(PayoutOut):
    user_id: uuid.UUID
    user_name: str
    user_email: str
    sentence_count: int
    verified_count: int = 0
    accuracy_rate: float = 0.0
    provider_reference: str | None = None
    rejection_reason: str | None = None
    processed_at: datetime | None = None


class MarkPaidIn(BaseModel):
    provider_reference: str = Field(min_length=3, max_length=100)


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class SettingsOut(BaseModel):
    rate_ugx: int
    min_reward_ugx: int
    min_cashout_ugx: int
    max_budget_ugx: int | None = None
    total_spent_ugx: int
    remaining_budget_ugx: int | None = None
    is_budget_exhausted: bool
    updated_at: datetime


class SettingsUpdateIn(BaseModel):
    max_budget_ugx: int | None = None
    rate_ugx: int | None = Field(default=None, gt=0)
    min_reward_ugx: int | None = Field(default=None, ge=0)
    min_cashout_ugx: int | None = Field(default=None, gt=0)


class AdminOverviewOut(BaseModel):
    total_sentences: int
    validated_sentences: int
    verified_sentences: int
    unvalidated_sentences: int
    completion_percentage: float
    verified_percentage: float
    max_budget_ugx: int | None = None
    total_earned_ugx: int
    pending_payouts_ugx: int
    paid_out_ugx: int
    remaining_budget_ugx: int | None = None
    is_budget_exhausted: bool
    total_users: int
    validators_count: int
    reviewers_count: int
    admins_count: int


class AdminUserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: Literal["validator", "reviewer", "admin"]
    is_active: bool
    created_at: datetime
    validated_count: int
    verified_count: int = 0
    accuracy_rate: float = 0.0
    total_earned_ugx: int
    pending_ugx: int
    paid_out_ugx: int


class UserSentenceDetailOut(BaseModel):
    id: int
    noisy_english: str
    attempted: str
    clean_lug: str
    difficulty: Literal["easy", "medium", "hard"]
    reward_ugx: int
    verified: bool
    verified_at: datetime | None = None
    verified_by_name: str | None = None
    validated_at: datetime
    payout_id: uuid.UUID | None = None
    paid_status: bool = False


class UserQualityProfileOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: Literal["validator", "reviewer", "admin"]
    is_active: bool
    created_at: datetime
    validated_count: int
    verified_count: int
    pending_review_count: int
    accuracy_rate: float
    total_earned_ugx: int
    pending_ugx: int
    paid_out_ugx: int
    recent_sentences: list[UserSentenceDetailOut] = []


class AdminUserUpdateIn(BaseModel):
    role: Literal["validator", "reviewer", "admin"] | None = None
    is_active: bool | None = None


class ReviewSentenceOut(BaseModel):
    id: int
    noisy_english: str
    attempted: str
    clean_lug: str
    difficulty: Literal["easy", "medium", "hard"]
    reward_ugx: int
    validated_by_id: uuid.UUID
    validator_name: str
    validator_email: str | None = None
    validated_at: datetime
    verified: bool


class ReviewValidatorOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    count: int


class ReviewActionIn(BaseModel):
    clean_lug: str | None = None
    rejection_reason: str | None = None


class DatasetExportHistoryOut(BaseModel):
    id: uuid.UUID
    exported_by_name: str
    sentence_count: int
    scope: Literal["verified_only", "all_validated"]
    only_new: bool
    file_name: str
    created_at: datetime


class DatasetExportStatsOut(BaseModel):
    total_validated: int
    total_verified: int
    unexported_verified: int
    unexported_validated: int
    last_export_at: datetime | None = None
    total_exports_count: int
    recent_exports: list[DatasetExportHistoryOut] = []



# Support Tickets & Role-Routed Communication Schemas
TicketCategory = Literal["clinical_terminology", "review_dispute", "payout_issue", "role_request", "general"]
TicketStatus = Literal["open", "in_progress", "resolved"]
TargetRole = Literal["reviewer", "admin"]


class TicketMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=5000)


class TicketMessageOut(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    sender_id: uuid.UUID
    sender_name: str
    sender_role: Role
    message: str
    created_at: datetime


class TicketCreateIn(BaseModel):
    category: TicketCategory
    subject: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=5, max_length=5000)
    sentence_id: int | None = None
    payout_id: uuid.UUID | None = None


class TicketStatusUpdateIn(BaseModel):
    status: TicketStatus


class TicketOut(BaseModel):
    id: uuid.UUID
    author_id: uuid.UUID
    author_name: str
    author_email: str
    author_role: Role
    category: TicketCategory
    target_role: TargetRole
    subject: str
    status: TicketStatus
    sentence_id: int | None = None
    payout_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    message_count: int = 1
    last_message_preview: str = ""


class TicketDetailOut(TicketOut):
    messages: list[TicketMessageOut] = []


# Public Transparency, Verifiable Certificates & Self-Serve Reviewer Qualification
class PublicPayoutItemOut(BaseModel):
    masked_name: str
    amount_ugx: int
    provider: Provider
    paid_at: datetime
    masked_reference: str | None = None


class PublicStatsOut(BaseModel):
    target_sentences: int
    total_sentences: int
    validated_sentences: int
    verified_sentences: int
    validated_percentage: float
    verified_percentage: float
    contributors_count: int
    registered_contributors_count: int = 0
    validators_count: int
    reviewers_count: int
    verified_earnings_ugx: int = 0
    total_paid_ugx: int
    completed_payouts_count: int
    min_cashout_ugx: int
    recent_payouts: list[PublicPayoutItemOut] = []


class CertificateTrackOut(BaseModel):
    tier: Literal["validator", "reviewer"]
    title: str
    description: str
    threshold: int
    current_count: int
    progress_pct: float
    unlocked: bool
    code: str | None = None
    issued_at: datetime | None = None


class ReviewerLadderOut(BaseModel):
    min_verified: int
    min_accuracy: float
    current_verified: int
    current_accuracy: float
    is_eligible: bool
    has_pending_application: bool
    pending_ticket_id: uuid.UUID | None = None


class CredentialsOut(BaseModel):
    user_id: uuid.UUID
    full_name: str
    role: Role
    validated_count: int
    verified_count: int
    reviewed_count: int
    accuracy_rate: float
    reviewer_ladder: ReviewerLadderOut
    certificates: list[CertificateTrackOut]


class ReviewerApplicationIn(BaseModel):
    pathway: Literal["fast_track", "diagnostic_quiz"]
    background: str = Field(min_length=3, max_length=200)
    diagnostic_answers: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)


class ReviewerApplicationOut(BaseModel):
    ticket_id: uuid.UUID
    status: TicketStatus
    pathway: Literal["fast_track", "diagnostic_quiz"]
    message: str


class PublicCertificateOut(BaseModel):
    code: str
    tier: Literal["validator", "reviewer"]
    title: str
    recipient_name: str
    role: Role
    verified_translations_count: int
    reviewed_sentences_count: int
    issued_at: datetime
    organization: str
    status: Literal["valid"] = "valid"

