import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.auth import require_admin, require_auth
from app.api.errors import ApiError
from app.db import SessionDep
from app.domain.profile import ProfileData
from app.models import Creator, CreatorProfile
from app.schemas import CreatorSummary, ProfileResponse, ProfileUpdate
from app.services.profile import StaleProfileError, get_current_profile, save_profile_version
from app.services.views import creator_or_404

router = APIRouter(prefix="/api/creators", tags=["creators"])


@router.get("", response_model=list[CreatorSummary], dependencies=[Depends(require_auth)])
async def list_creators(session: SessionDep) -> list[CreatorSummary]:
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


@router.get(
    "/{creator_id}/profile", response_model=ProfileResponse, dependencies=[Depends(require_admin)]
)
async def get_profile(creator_id: uuid.UUID, session: SessionDep) -> ProfileResponse:
    await creator_or_404(session, creator_id)
    version, data = await get_current_profile(session, creator_id)
    return ProfileResponse(creator_id=creator_id, version=version, data=data)


@router.put(
    "/{creator_id}/profile", response_model=ProfileResponse, dependencies=[Depends(require_admin)]
)
async def update_profile(
    creator_id: uuid.UUID, body: ProfileUpdate, session: SessionDep
) -> ProfileResponse:
    """Rate card, rules and voice. Saves a NEW version (offers keep the version they were
    checked against); it takes the same lock as a commit, so it never interleaves with one."""
    await creator_or_404(session, creator_id)
    try:
        version = await save_profile_version(
            session, creator_id, body.data, expected_version=body.expected_version
        )
    except StaleProfileError as exc:
        raise ApiError(
            409, "stale_profile", "Someone saved a newer version. Reload and try again."
        ) from exc
    return ProfileResponse(
        creator_id=creator_id, version=version, data=ProfileData.model_validate(body.data)
    )
