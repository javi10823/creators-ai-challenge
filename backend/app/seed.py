"""Idempotent seed: inserts what is missing, never overwrites edited profiles.

Natural keys: creator.slug, (creator, brand) for active deals. The profile is only
created when the creator has none (version 1); later edits are new versions.
Sample conversations that need a real graph run (awaiting creator, closed deal) are
added in block 3, once the agent exists.
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_scope
from app.domain.profile import (
    LUCIA,
    LUCIA_DEALS,
    TOMAS,
    TOMAS_DEALS,
    ActiveDealData,
    ProfileData,
)
from app.models import ActiveDeal, Creator, CreatorProfile

SEED: list[tuple[str, str, ProfileData, list[ActiveDealData]]] = [
    ("lucia-ferraro", "Lucía Ferraro", LUCIA, LUCIA_DEALS),
    ("tomas-ibarra", "Tomás Ibarra", TOMAS, TOMAS_DEALS),
]


async def seed(session: AsyncSession) -> None:
    for slug, name, profile, deals in SEED:
        creator = await session.scalar(select(Creator).where(Creator.slug == slug))
        if creator is None:
            creator = Creator(slug=slug, name=name)
            session.add(creator)
            await session.flush()

        has_profile = await session.scalar(
            select(CreatorProfile.id).where(CreatorProfile.creator_id == creator.id).limit(1)
        )
        if has_profile is None:
            session.add(
                CreatorProfile(
                    creator_id=creator.id,
                    version=1,
                    data=profile.model_dump(mode="json"),
                )
            )

        for deal in deals:
            exists = await session.scalar(
                select(ActiveDeal.id).where(
                    ActiveDeal.creator_id == creator.id, ActiveDeal.brand == deal.brand
                )
            )
            if exists is None:
                session.add(ActiveDeal(creator_id=creator.id, **deal.model_dump()))


async def main() -> None:
    async with session_scope() as session:
        await seed(session)
    print("seed ok")


if __name__ == "__main__":
    asyncio.run(main())
