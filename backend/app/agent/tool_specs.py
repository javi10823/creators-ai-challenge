"""Tool definitions the negotiating model sees (names, descriptions, input schemas).

The model never does arithmetic and never writes a total: it proposes a content fee and the
structure of a deal; code prices it, checks it against the creator's rules and stages it.
Action tools END the turn; read tools may be called any number of times first.
"""

from typing import Any

from pydantic import BaseModel, Field

from app.agent.schemas import LineDraft, TermsDraft

_TERMS = (
    "The complete terms: lines (rate-card key + quantity; a key ending in _3 is a set of three "
    'counted as quantity 1), content_fee as text ("1650.00"), usage and exclusivity each with '
    "status 'none' or 'requested' plus days when requested (exclusivity also needs category; "
    "leave their fee null, code fills it from the rate card), net_days, go_live (ISO date the "
    "brand gave, resolved against today's date from the profile; never a date you made up), "
    "content_language (the language the content is made in), category (an entry of "
    "category_vocabulary), is_gifting (true only for a product-only deal) and non_standard "
    "(extras being granted beyond the standard terms; empty for a normal offer)."
)


class GetProfileArgs(BaseModel):
    pass


class PriceTermsArgs(BaseModel):
    lines: list[LineDraft] = Field(
        description="The deliverables to price: rate-card key and quantity. A key ending in _3 "
        "is a set of three counted as quantity 1."
    )
    content_fee: str | None = Field(
        default=None,
        description='The content fee you are considering, as text ("1550.00"). Omit it to '
        "price at list (or at the bundle price when apply_bundle is true).",
    )
    usage_days: int | None = Field(
        default=None, description="Days of paid usage to price. Omit when there is none."
    )
    exclusivity_days: int | None = Field(
        default=None, description="Days of exclusivity to price. Omit when there is none."
    )
    apply_bundle: bool = Field(
        default=False,
        description="Price the content at the bundle rate when the scope qualifies. Ignored if "
        "content_fee is given.",
    )


class CheckTermsArgs(BaseModel):
    terms: TermsDraft = Field(description=_TERMS)


class ProposeTermsArgs(BaseModel):
    terms: TermsDraft = Field(description=_TERMS)
    rationale: str = Field(
        description="The brief for the writer: the argument to make to the brand, in two or "
        "three plain sentences. Why this price for this scope (audience figures from the "
        'profile written like "180k", fit with the product, usage as a separate license), what '
        "was traded if you moved, and what you are holding firm on. The only amounts and day "
        "counts allowed here are the ones in these terms and the brand's own. Nothing internal: "
        "no floor, no limits, no mention of rules or approvals."
    )


class EscalateArgs(BaseModel):
    reason: str = Field(
        description="For the creator: what the brand wants, what you already tried, and which "
        "rule it is still outside of. Internal figures are fine here."
    )
    recommendation: str = Field(
        description="For the creator: what you would do and why, starting with the verdict "
        '("Take it: ...", "Pass: ...", "Counter at ...: ..."). One or two sentences.'
    )
    brand_quote: str = Field(
        description="The brand's own words that state its position, copied verbatim."
    )
    proposal: TermsDraft | None = Field(
        default=None,
        description="The exact terms the creator would be approving, in the same shape as "
        "propose_terms; the approval covers these terms and no others. Null only when you need "
        "the creator to supply something first, such as a price for a deliverable that is not "
        "on the rate card.",
    )


class DeclineArgs(BaseModel):
    reason: str = Field(
        description='Why, in a short phrase that is safe to say to the brand ("not a category '
        'she works with", "an existing commitment in that category"). Do not name other '
        "brands or quote internal rules."
    )
    reopen_after: str | None = Field(
        default=None,
        description="ISO date after which this could work (the end date of the clashing "
        "commitment). Null when the door is not expected to reopen.",
    )


class AskBrandArgs(BaseModel):
    missing: list[str] = Field(
        description="What you need, one short item each, phrased so it can be shown to the "
        'brand and in the language the brand writes in ("the go-live date", "si van a pautar '
        'el contenido y por cuánto tiempo"). At most three or four.'
    )
    note: str = Field(
        default="",
        description="Guidance for the writer: what to acknowledge or answer before asking. "
        "When the brand has named a scope, you may give its list price from price_terms "
        "(list_content) to anchor; no other amount and nothing internal.",
    )


ACTION_TOOLS = {"propose_terms", "escalate_to_creator", "decline", "ask_brand"}

_SPECS: list[tuple[str, str, type[BaseModel]]] = [
    (
        "get_creator_profile",
        "Read who you represent and what they allow. Call it once, at the start of every turn. "
        "Returns the audience and voice; today's date (use it to resolve relative dates and "
        "lead time); the rate card (key, label, list_price, whether the item needs the "
        "creator's approval); how paid usage and exclusivity are priced per 30 days and their "
        "maximum days; the bundle rule if any; the maximum payment terms; blocked categories "
        "and categories that need approval; minimum lead time; content languages; the creator's "
        "own notes; the standard terms a fee buys; active commitments with their end dates; and "
        "the category vocabulary. Fields ending in _internal (the floor) tell you how far you "
        "may concede. They are never said or hinted to the brand and never go into a rationale "
        "or note.",
        GetProfileArgs,
    ),
    (
        "price_terms",
        "Price a scope with exact arithmetic. Use it for every amount you intend to propose and "
        "to compare options (with or without exclusivity, a shorter usage window, one more "
        "deliverable at the bundle rate); never do the math yourself. Returns list_content (the "
        "opening price for the scope), bundle_content_fee (null when no bundle applies), the "
        "content_fee it priced, the usage_fee and exclusivity_fee that go on top of that fee, "
        "the total, and unpriced_deliverables (keys that are not on the rate card and need the "
        "creator). floor_content_internal and lowest_acceptable_total_internal mark the limit "
        "of what you may propose on your own; they are for your decision only. Does not check "
        "the other rules and does not stage anything.",
        PriceTermsArgs,
    ),
    (
        "check_terms",
        "Dry run: would these exact terms be allowed right now? Returns ok, the total, and "
        "problems, each with a kind: 'block' (blocked category or a clash with an active "
        "commitment: decline), 'needs_approval' (outside the creator's rules: rework it or "
        "escalate) or 'missing' (a fact to get from the brand, or a field you left undecided). "
        "Use it to test the brand's own position or to choose between proposing and "
        "escalating. Not needed right before propose_terms, which runs the same check. Stages "
        "nothing.",
        CheckTermsArgs,
    ),
    (
        "propose_terms",
        "Action: put these exact terms to the brand as the offer. Use it for an opening quote, "
        "a counter, or to meet the brand's position when it is inside the rules. It is staged "
        "only if the terms are allowed (or the creator approved exactly these terms) and are "
        "not worse for the creator than what the brand already offers; otherwise it returns "
        "staged=false with the problems and your turn continues. When staged, your turn ends: "
        "a writer drafts the message from your rationale and the offer card is attached to it.",
        ProposeTermsArgs,
    ),
    (
        "escalate_to_creator",
        "Action: ask the creator to decide. Use it when the brand has made its position clear "
        "and it is still outside the rules after you worked it, or when the request needs the "
        "creator by nature (an approval category, a deliverable that needs approval or has no "
        "price, a rush date, gifting, anything outside the standard terms). Not for a low first "
        "offer you have not yet countered, and not for blocked categories or clashes, which you "
        "decline. The brand is told you are checking with the creator; the creator sees the "
        "brand's words, your proposal, your reason and your recommendation. Ends your turn.",
        EscalateArgs,
    ),
    (
        "decline",
        "Action: turn the brand down politely. Use it for a blocked category, a clash with an "
        "active commitment, or after the creator said no and the brand will not move. A low "
        "offer alone is not a reason to decline: counter it. Ends your turn.",
        DeclineArgs,
    ),
    (
        "ask_brand",
        "Action: ask the brand for facts you need before you can make or adjust an offer "
        "(deliverables, product, go-live date, whether and how long they will run ads). Never "
        "ask for their budget as a condition for quoting. When the brand only asked a "
        "question, put the answer in the note and use missing for what you still need from "
        "them. Ends your turn.",
        AskBrandArgs,
    ),
]


def tool_specs() -> list[dict[str, Any]]:
    """Anthropic-format tool definitions."""
    return [
        {"name": name, "description": desc, "input_schema": args.model_json_schema()}
        for name, desc, args in _SPECS
    ]


ARG_MODELS: dict[str, type[BaseModel]] = {name: args for name, _, args in _SPECS}
