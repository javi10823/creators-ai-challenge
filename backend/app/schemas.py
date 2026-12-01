"""API schemas. Separate request/response models; money always travels as text."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, PlainSerializer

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
