"""The deal sheet: a structured, always-current picture of a negotiation.

Internal data (`deal_sheets.data`) is what the agent knows. The PUBLIC projection is what
the brand's UI may show: it never contains floors, rules or pending internal proposals.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.terms import Terms
from app.models import DealSheet, Offer
from app.services.profile import FRESH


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
    """What the brand may see: their own asks and OUR offer card. Nothing internal."""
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
    return {
        "brand_terms": brand.model_dump(mode="json") if brand else None,
        "current_offer": (
            {"id": str(offer.id), "terms": offer.terms, "total": str(offer.total)}
            if offer
            else None
        ),
    }
