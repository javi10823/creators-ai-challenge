import uuid

from fastapi import APIRouter, Depends

from app.api.auth import require_admin
from app.db import SessionDep
from app.schemas import MetricsOut, TraceEventOut
from app.services import views

# The trace contains floors and internal rules: it never appears in the brand's chat view.
router = APIRouter(tags=["inspector"], dependencies=[Depends(require_admin)])


@router.get("/api/conversations/{conversation_id}/trace", response_model=list[TraceEventOut])
async def conversation_trace(
    conversation_id: uuid.UUID, session: SessionDep
) -> list[TraceEventOut]:
    return await views.trace(session, conversation_id)


@router.get("/api/metrics", response_model=MetricsOut)
async def get_metrics(session: SessionDep) -> MetricsOut:
    return await views.metrics(session)
