"""API schemas. Separate request/response models; money always travels as text."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.domain.profile import ProfileData
from app.textutil import clean_text

# Decimal in Python, "1200.00" on the wire. Never float.
MoneyStr = Annotated[Decimal, PlainSerializer(lambda v: f"{v:.2f}", return_type=str)]


class CreatorSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    handle: str
    vertical: str
    audience: str
    profile_version: int


class CreatorRef(BaseModel):
    id: UUID
    name: str
    slug: str


class ProfileResponse(BaseModel):
    creator_id: UUID
    version: int
    data: ProfileData


class ProfileUpdate(BaseModel):
    expected_version: int  # the version the editor loaded; a newer one refuses the save
    data: ProfileData


class ConversationCreate(BaseModel):
    creator_id: UUID
    brand_name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=4000)
    input_id: UUID | None = None  # client-generated: retrying the same id never duplicates

    @field_validator("brand_name", "text", mode="before")
    @classmethod
    def _no_nul(cls, v: Any) -> Any:
        return clean_text(v) if isinstance(v, str) else v


class MessageCreate(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    input_id: UUID | None = None

    @field_validator("text", mode="before")
    @classmethod
    def _no_nul(cls, v: Any) -> Any:
        return clean_text(v) if isinstance(v, str) else v


class Submitted(BaseModel):
    conversation_id: UUID
    input_id: UUID
    after_seq: int  # open the stream with this: it replays every agent message after it


class MessageOut(BaseModel):
    id: UUID
    seq: int
    role: str
    kind: str
    content: str
    created_at: datetime
    card: dict[str, Any] | None = None  # the structured offer card, for offer messages


class AgreementBrief(BaseModel):
    id: UUID
    total: MoneyStr
    first_brand_offer: MoneyStr | None
    uplift: str | None
    created_at: datetime


class ActiveInput(BaseModel):
    input_id: UUID
    after_seq: int


class ConversationOut(BaseModel):
    id: UUID
    creator: CreatorRef
    brand_name: str
    status: str
    awaiting_creator: bool
    messages: list[MessageOut]
    deal_sheet: dict[str, Any]  # public projection: never floors or internal rules
    agreement: AgreementBrief | None
    last_seq: int
    active_input: ActiveInput | None = None  # a run in progress: lets a returning client follow it


class InboxItem(BaseModel):
    id: UUID
    brand_name: str
    status: str
    bucket: Literal["attention", "active", "done", "filtered"]
    priority_score: str
    priority_reason: str
    needs_attention: bool
    brand_offer: MoneyStr | None
    our_offer: MoneyStr | None
    filtered_reason: str | None
    last_message: str
    updated_at: datetime


class InboxOut(BaseModel):
    items: list[InboxItem]
    filtered: list[InboxItem]


class EscalationOut(BaseModel):
    id: UUID
    conversation_id: UUID
    brand_name: str
    kind: str
    status: str
    brand_quote: str
    reasons: list[dict[str, Any]]
    recommendation: str | None
    proposal_card: dict[str, Any] | None
    proposal_total: MoneyStr | None
    answer: dict[str, Any] | None
    derived_from: UUID | None = (
        None  # the original request this draft came from (same card in the UI)
    )
    instruction: str | None = None  # what the creator wrote, when this is a draft from free text
    created_at: datetime


class AnswerRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)
    input_id: UUID | None = None

    @field_validator("note", mode="before")
    @classmethod
    def _no_nul(cls, v: Any) -> Any:
        return clean_text(v) if isinstance(v, str) else v


class InterpretRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)

    @field_validator("text", mode="before")
    @classmethod
    def _no_nul(cls, v: Any) -> Any:
        return clean_text(v) if isinstance(v, str) else v


class InterpretOut(BaseModel):
    understood: bool
    question: str | None = None
    escalation_id: UUID | None = None
    summary: str | None = None
    card: dict[str, Any] | None = None
    needs_approval: list[str] = []


class AgreementOut(BaseModel):
    id: UUID
    conversation_id: UUID
    brand_name: str
    total: MoneyStr
    first_brand_offer: MoneyStr | None
    uplift: str | None  # "2.50" = 2.5x; None when there was no money offer to compare with
    comparable: bool  # same scope as the brand's first offer
    card: dict[str, Any]
    created_at: datetime


class AgreementAggregate(BaseModel):
    count: int
    comparable_count: int
    total_closed: MoneyStr
    total_first_offers: MoneyStr
    uplift: str | None


class AgreementsOut(BaseModel):
    items: list[AgreementOut]
    aggregate: AgreementAggregate


class TraceEventOut(BaseModel):
    id: int
    run_id: UUID
    kind: str
    name: str
    input: Any = None
    output: Any = None
    error: str | None
    model: str | None
    tokens_in: int | None
    tokens_out: int | None
    duration_ms: int | None
    started_at: datetime


class MetricsOut(BaseModel):
    conversations_by_status: dict[str, int]
    agreements: int
    escalations: int
    commit_rejections: int
    safe_template_fallbacks: int
    guard_rewrites: int
    llm_calls: int
    tokens_in: int
    tokens_out: int
    avg_run_ms: int | None
