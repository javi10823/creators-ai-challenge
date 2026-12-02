"""The deal sheet: a structured, always-current picture of a negotiation.

Internal data (`deal_sheets.data`) is what the agent knows. The PUBLIC projection is what
the brand's UI may show: it never contains floors, rules or pending internal proposals.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.card import offer_card
from app.domain.terms import Terms
from app.models import Conversation, DealSheet, Offer
from app.services.conversations import lock_conversation
from app.services.profile import FRESH, Profiles


async def get_brand_terms(session: AsyncSession, conversation_id: uuid.UUID) -> Terms | None:
    row = await session.scalar(
        select(DealSheet)
        .where(DealSheet.conversation_id == conversation_id)
        .execution_options(**FRESH)
    )
    raw = (row.data or {}).get("brand_terms") if row else None
    return Terms.model_validate(raw) if raw else None


async def save_brand_terms(
    session: AsyncSession, conversation_id: uuid.UUID, terms: Terms, summary: str = ""
) -> None:
    # Locks before the insert: a new row's foreign key share-locks the conversation, and a
    # concurrent writer holding the creator lock would then deadlock with us.
    await lock_conversation(session, conversation_id)
    row = await session.get(DealSheet, conversation_id, populate_existing=True)
    data: dict[str, Any] = dict(row.data) if row else {}
    data["brand_terms"] = terms.model_dump(mode="json")
    if summary:
        data["last_summary"] = summary
    if row is None:
        session.add(DealSheet(conversation_id=conversation_id, data=data))
    else:
        row.data = data
        row.version += 1
    await session.flush()


async def public_sheet(session: AsyncSession, conversation_id: uuid.UUID) -> dict[str, Any]:
    """What the brand may see, as structured cards the UI renders (never HTML, never anything
    internal): what THEY have asked for so far, and OUR current offer."""
    conv = await session.get(Conversation, conversation_id)
    profiles = Profiles(session, conv.creator_id)
    brand = await get_brand_terms(session, conversation_id)
    offer = await session.scalar(
        select(Offer)
        .where(
            Offer.conversation_id == conversation_id,
            Offer.author == "agent",
            Offer.superseded.is_(False),
        )
        .execution_options(**FRESH)
    )
    brand_card = None
    if brand is not None:
        brand_card = offer_card(brand, await profiles.get())
        brand_card.pop("standard_terms", None)  # only the card of an offer carries these
    return {
        "brand_card": brand_card,
        "offer": (
            {
                "id": str(offer.id),
                "total": str(offer.total),
                "card": offer_card(
                    Terms.model_validate(offer.terms), await profiles.get(offer.profile_version)
                ),
            }
            if offer
            else None
        ),
    }
