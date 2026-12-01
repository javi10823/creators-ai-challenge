"""Creator profile: rate card, rules, standard terms, voice.

These are the Pydantic shapes stored (as JSON) in `creator_profiles` and edited from the
creator view. Money is Decimal everywhere; it only becomes text at the API boundary.
"""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.domain.terms import Money


class RateItem(BaseModel):
    key: str
    label: str
    platform: str
    list_price: Money
    floor: Money
    # Needs the creator's approval to sell at all (e.g. Tomás: dedicated video).
    needs_approval: bool = False

    @model_validator(mode="after")
    def _floor_not_above_list(self) -> "RateItem":
        if self.floor > self.list_price:
            raise ValueError(f"{self.label}: the floor cannot be higher than the list price")
        return self


class SurchargeRule(BaseModel):
    """Usage rights / exclusivity: +rate_pct of the content fee per 30-day block."""

    rate_pct: Decimal = Field(ge=0)
    max_days: int = Field(ge=0)


class BundleRule(BaseModel):
    min_deliverables: int = Field(ge=2)
    max_discount_pct: Decimal = Field(ge=0, le=100)


class Rules(BaseModel):
    usage: SurchargeRule
    exclusivity: SurchargeRule
    bundle: BundleRule | None = None
    max_net_days: int = Field(ge=0)
    blocked_categories: list[str]
    approval_categories: list[str] = []
    approve_gifting: bool = True  # product-only / no-fee deals need approval
    min_lead_days: int | None = None  # goes live in fewer days than this -> approval
    content_languages: list[str]
    notes: str = ""


class StandardTerms(BaseModel):
    """What a fee buys by default. Anything beyond this is a non-standard request."""

    items: list[str]


class ProfileData(BaseModel):
    handle: str
    vertical: str
    audience: str
    chat_languages: list[str]
    currency: str = "USD"
    voice: str
    rate_card: list[RateItem]
    rules: Rules
    standard_terms: StandardTerms


class ActiveDealData(BaseModel):
    brand: str
    category: str
    starts_on: date
    ends_on: date  # inclusive
    note: str = ""
    exclusive: bool = True


STANDARD_TERMS = StandardTerms(
    items=[
        "Organic publication on the creator's own channels.",
        "Paid usage (ads / whitelisting) only if priced as a license, running from publication.",
        "One round of revisions, no re-shoots.",
        "No raw files and no sublicensing.",
        "Exclusivity covers the brand's category only, for the agreed window.",
        "Payment due N days after publication, fee excludes taxes.",
        "No performance guarantees.",
    ]
)

LUCIA = ProfileData(
    handle="@lu.moves",
    vertical="Fitness & wellness",
    audience="Instagram 180k · TikTok 240k",
    chat_languages=["es", "en"],
    voice="Warm and upbeat, short messages, the occasional emoji.",
    rate_card=[
        RateItem(
            key="ig_reel",
            label="Instagram Reel",
            platform="instagram",
            list_price=Decimal(1200),
            floor=Decimal(950),
        ),
        RateItem(
            key="ig_stories_3",
            label="Instagram Stories (set of 3)",
            platform="instagram",
            list_price=Decimal(450),
            floor=Decimal(350),
        ),
        RateItem(
            key="tiktok_video",
            label="TikTok video",
            platform="tiktok",
            list_price=Decimal(1000),
            floor=Decimal(800),
        ),
    ],
    rules=Rules(
        usage=SurchargeRule(rate_pct=Decimal(30), max_days=90),
        exclusivity=SurchargeRule(rate_pct=Decimal(25), max_days=60),
        bundle=BundleRule(min_deliverables=3, max_discount_pct=Decimal(10)),
        max_net_days=30,
        blocked_categories=[
            "alcohol",
            "betting",
            "fast food",
            "weight-loss supplements",
        ],
        approval_categories=["dietary supplement"],
        approve_gifting=True,
        content_languages=["es", "en"],
        notes=(
            "Usage above 90 days (up to ~6 months for a really big brand): ask her first. "
            "'I hate exclusivity.'"
        ),
    ),
    standard_terms=STANDARD_TERMS,
)

TOMAS = ProfileData(
    handle="TechConTomi",
    vertical="Tech & gaming",
    audience="YouTube 420k · Twitch 35k",
    chat_languages=["es"],
    voice="Direct and professional, dry humor, no emojis.",
    rate_card=[
        RateItem(
            key="yt_integration",
            label="YouTube integration (60-90 s)",
            platform="youtube",
            list_price=Decimal(3500),
            floor=Decimal(2800),
        ),
        RateItem(
            key="yt_dedicated",
            label="Dedicated YouTube video",
            platform="youtube",
            list_price=Decimal(9000),
            floor=Decimal(7500),
            needs_approval=True,
        ),
        RateItem(
            key="yt_short",
            label="YouTube Short",
            platform="youtube",
            list_price=Decimal(900),
            floor=Decimal(700),
        ),
        RateItem(
            key="twitch_mention",
            label="Twitch stream mention",
            platform="twitch",
            list_price=Decimal(600),
            floor=Decimal(450),
        ),
    ],
    rules=Rules(
        usage=SurchargeRule(rate_pct=Decimal(20), max_days=180),
        exclusivity=SurchargeRule(rate_pct=Decimal(30), max_days=90),
        bundle=None,
        max_net_days=45,
        blocked_categories=["crypto / trading", "betting and casinos", "payday loans"],
        approval_categories=[],
        approve_gifting=True,
        min_lead_days=7,
        content_languages=["es"],
        notes="'I don't really do English content.'",
    ),
    standard_terms=STANDARD_TERMS,
)

# Assumed year: the brief is dated Dec 2026, so "mid-January" is Jan 2027.
LUCIA_DEALS = [
    ActiveDealData(
        brand="Hidra",
        category="sports drinks",
        starts_on=date(2026, 11, 1),
        ends_on=date(2027, 1, 15),
        note="'I'm with them until mid-January, I can't touch that category.'",
    )
]
TOMAS_DEALS = [
    ActiveDealData(
        brand="NovaGear",
        category="gaming peripherals",
        starts_on=date(2026, 10, 1),
        ends_on=date(2026, 12, 31),
        note="Exclusive on gaming peripherals through the end of December.",
    )
]
