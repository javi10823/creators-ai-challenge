from fastapi import APIRouter
from sqlalchemy import select

from app.db import SessionDep
from app.models import Creator, CreatorProfile
from app.schemas import CreatorSummary

router = APIRouter(prefix="/api/creators", tags=["creators"])


@router.get("", response_model=list[CreatorSummary])
async def list_creators(
    session: SessionDep,
) -> list[CreatorSummary]:
    creators = (await session.scalars(select(Creator).order_by(Creator.name))).all()
    out: list[CreatorSummary] = []
    for c in creators:
        profile = await session.scalar(
            select(CreatorProfile)
            .where(CreatorProfile.creator_id == c.id)
            .order_by(CreatorProfile.version.desc())
            .limit(1)
        )
        if profile is None:
            continue
        out.append(
            CreatorSummary(
                id=c.id,
                slug=c.slug,
                name=c.name,
                handle=profile.data["handle"],
                vertical=profile.data["vertical"],
                audience=profile.data["audience"],
                profile_version=profile.version,
            )
        )
    return out
