"""ORM tables. These never leave the persistence layer: the API uses Pydantic schemas.

Source of truth for everything that matters (messages, offers, approvals, agreements).
The LangGraph checkpoint only holds control flow (see PLAN.md section 2).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

import sqlalchemy as sa
from sqlalchemy import ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Money = Numeric(12, 2)


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
    }


class Creator(Base):
    __tablename__ = "creators"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(40), unique=True)  # natural key for the seed
    name: Mapped[str] = mapped_column(String(120))


class CreatorProfile(Base):
    """Append-only. The current profile is the row with the highest version.

    Offers and agreements record the version they were checked against.
    """

    __tablename__ = "creator_profiles"
    __table_args__ = (UniqueConstraint("creator_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id"))
    version: Mapped[int]
    data: Mapped[dict[str, Any]]  # ProfileData
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class ActiveDeal(Base):
    """Commitments that block categories over an absolute date interval."""

    __tablename__ = "active_deals"
    __table_args__ = (UniqueConstraint("creator_id", "brand"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id"))
    brand: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(120))
    starts_on: Mapped[date]
    ends_on: Mapped[date]  # inclusive
    exclusive: Mapped[bool] = mapped_column(default=True)
    note: Mapped[str] = mapped_column(Text, default="")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id"), index=True)
    brand_name: Mapped[str] = mapped_column(String(160))
    # new | qualifying | negotiating | awaiting_brand | awaiting_creator
    # | closed | declined | lost | spam
    status: Mapped[str] = mapped_column(String(24), default="new", index=True)
    filtered_reason: Mapped[str | None] = mapped_column(Text)  # spam / blocked / nonsense
    priority_score: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0)
    priority_reason: Mapped[str] = mapped_column(Text, default="")
    # Highest message seq the graph has already processed (control-flow bookkeeping).
    last_processed_seq: Mapped[int] = mapped_column(default=0)
    first_brand_offer: Mapped[Decimal | None] = mapped_column(Money)
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=sa.func.now(), onupdate=sa.func.now()
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("conversation_id", "seq"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    seq: Mapped[int]
    role: Mapped[str] = mapped_column(String(12))  # brand | agent | creator | system
    kind: Mapped[str] = mapped_column(String(16), default="text")  # text | offer_card | wait
    content: Mapped[str] = mapped_column(Text)
    offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("offers.id"))
    # Set by the understanding step for brand messages: what the brand meant, and which
    # of our offers it answers. An agreement needs a clean acceptance of a specific offer.
    intent: Mapped[str | None] = mapped_column(String(24))
    refers_offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("offers.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class Input(Base):
    """Durable inbox. Every brand message / creator answer is stored here first, with a
    client-generated id, so a retry returns the stored result and a crash can be resumed."""

    __tablename__ = "inputs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)  # client-generated
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # brand_message | creator_answer
    payload: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|processing|applied
    result: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class DealSheet(Base):
    __tablename__ = "deal_sheets"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id"), primary_key=True
    )
    version: Mapped[int] = mapped_column(default=1)
    data: Mapped[dict[str, Any]]  # internal projection; the public one is derived from it
    updated_at: Mapped[datetime] = mapped_column(
        server_default=sa.func.now(), onupdate=sa.func.now()
    )


class Offer(Base):
    """Immutable. Created only by commit_offer."""

    __tablename__ = "offers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    author: Mapped[str] = mapped_column(String(8))  # brand | agent
    terms: Mapped[dict[str, Any]]
    terms_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[Decimal | None] = mapped_column(Money)
    profile_version: Mapped[int | None]
    superseded: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class Escalation(Base):
    __tablename__ = "escalations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12), default="approval")  # approval | post_close
    brand_quote: Mapped[str] = mapped_column(Text)
    proposal: Mapped[dict[str, Any]]
    proposal_hash: Mapped[str | None] = mapped_column(String(64))
    reasons: Mapped[list[Any]]
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|answered
    answer: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    answered_at: Mapped[datetime | None]


class Approval(Base):
    """Immutable permission for ONE exact set of terms (by hash)."""

    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    escalation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("escalations.id"))
    terms_hash: Mapped[str] = mapped_column(String(64))
    covers: Mapped[list[Any]]  # violation codes this approval covers
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    revoked_at: Mapped[datetime | None]


class Agreement(Base):
    __tablename__ = "agreements"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), unique=True)
    offer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offers.id"))
    acceptance_message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"))
    terms: Mapped[dict[str, Any]]
    terms_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[Decimal] = mapped_column(Money)
    first_brand_offer: Mapped[Decimal | None] = mapped_column(Money)
    profile_version: Mapped[int]
    approval_ids: Mapped[list[Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class AgentEvent(Base):
    """One step of an agent run (node, LLM call, tool call, decision, guard, commit).

    Written in its own transaction (see agent/tracing.py) so a rejected commit still leaves
    its trace. Not linked by foreign keys on purpose: tracing must never fail a write.
    """

    __tablename__ = "agent_events"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    input_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(String(12))  # node|llm|tool|decision|guard|commit
    name: Mapped[str] = mapped_column(String(80))
    input: Mapped[dict[str, Any] | None]
    output: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(60))
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    duration_ms: Mapped[int | None]
    started_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
