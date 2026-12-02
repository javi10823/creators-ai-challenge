"""Creator profile access. Editing and committing share one lock (the creator row), so a
profile edit can never interleave with a commit that is checking the old rules.

Lock order everywhere: creator first, then conversation. Never the other way round."""

import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.policy import Commitment, commitments_from_terms
from app.domain.profile import ProfileData
from app.domain.terms import Terms
from app.models import ActiveDeal, Agreement, Conversation, Creator, CreatorProfile

FRESH = {"populate_existing": True}  # always re-read after taking a lock (identity map)


class StaleProfileError(Exception):
    """The profile changed since the editor loaded it (someone saved in between)."""


async def lock_creator(session: AsyncSession, creator_id: uuid.UUID) -> None:
    """Serialise commits and profile edits for one creator."""
    await session.execute(select(Creator.id).where(Creator.id == creator_id).with_for_update())


async def get_current_profile(
    session: AsyncSession, creator_id: uuid.UUID
) -> tuple[int, ProfileData]:
    row = await session.scalar(
        select(CreatorProfile)
        .where(CreatorProfile.creator_id == creator_id)
        .order_by(CreatorProfile.version.desc())
        .limit(1)
        .execution_options(**FRESH)
    )
    if row is None:
        raise LookupError(f"creator {creator_id} has no profile")
    return row.version, ProfileData.model_validate(row.data)


class Profiles:
    """Profiles by version, read once each. An offer or agreement is rendered with the profile
    it was made under (labels, standard terms), never with whatever the creator edited later."""

    def __init__(self, session: AsyncSession, creator_id: uuid.UUID):
        self.session, self.creator_id = session, creator_id
        self._cache: dict[int | None, ProfileData] = {}

    async def get(self, version: int | None = None) -> ProfileData:
        """`None` is the current profile (for anything not bound to a version)."""
        if version not in self._cache:
            if version is None:
                _, data = await get_current_profile(self.session, self.creator_id)
            else:
                row = await self.session.scalar(
                    select(CreatorProfile).where(
                        CreatorProfile.creator_id == self.creator_id,
                        CreatorProfile.version == version,
                    )
                )
                if row is None:
                    raise LookupError(f"creator {self.creator_id} has no profile v{version}")
                data = ProfileData.model_validate(row.data)
            self._cache[version] = data
        return self._cache[version]


async def save_profile_version(
    session: AsyncSession,
    creator_id: uuid.UUID,
    data: ProfileData,
    expected_version: int | None = None,
) -> int:
    """Append a new profile version (the old one stays: offers refer to the version they were
    checked against). Pass the version the editor loaded: if someone saved in between, the
    edit is refused instead of silently overwriting theirs."""
    await lock_creator(session, creator_id)
    current = await session.scalar(
        select(func.max(CreatorProfile.version)).where(CreatorProfile.creator_id == creator_id)
    )
    if expected_version is not None and (current or 0) != expected_version:
        raise StaleProfileError(f"profile is at v{current}, editor had v{expected_version}")
    version = (current or 0) + 1
    session.add(
        CreatorProfile(creator_id=creator_id, version=version, data=data.model_dump(mode="json"))
    )
    await session.flush()
    return version


async def load_commitments(session: AsyncSession, creator_id: uuid.UUID) -> list[Commitment]:
    """Seeded active deals plus every agreement closed in the app for this creator."""
    out: list[Commitment] = []
    deals = (
        await session.scalars(
            select(ActiveDeal).where(ActiveDeal.creator_id == creator_id).execution_options(**FRESH)
        )
    ).all()
    for d in deals:
        out.append(
            Commitment(d.brand, d.category, d.starts_on, d.ends_on, d.exclusive, "active_deal")
        )
    rows = (
        await session.execute(
            select(Agreement, Conversation.brand_name)
            .join(Conversation, Conversation.id == Agreement.conversation_id)
            .where(Conversation.creator_id == creator_id)
            .execution_options(**FRESH)
        )
    ).all()
    for agreement, brand in rows:
        out.extend(commitments_from_terms(brand, Terms.model_validate(agreement.terms)))
    return out


def today_default() -> date:
    return get_settings().today()
