"""Executes the model's tool calls. All logic is in code; the model only chooses."""

import json
import re
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.agent.context import Ctx
from app.agent.schemas import draft_to_terms
from app.agent.tool_specs import ACTION_TOOLS, ARG_MODELS
from app.agent.tracing import Tracer, jsonable
from app.domain.authorize import approvable, authorize
from app.domain.categories import canon, lineage, vocabulary
from app.domain.compare import brand_is_strictly_better
from app.domain.policy import evaluate
from app.domain.pricing import bundle_fee, content_range, fill_surcharges, quote
from app.domain.terms import Line, Presence, Surcharge, Terms, _strict_money


def _money(d: Decimal | None) -> str | None:
    return None if d is None else f"{d:.2f}"


def _problems(auth) -> list[dict[str, Any]]:
    out = [
        {"code": v.code.value, "kind": v.kind.value, "message": v.message}
        for v in auth.blocked + auth.uncovered
    ]
    out += [
        {"code": "need_info", "kind": "missing", "message": f"missing: {f}"} for f in auth.need_info
    ]
    out += [
        {"code": "incomplete", "kind": "missing", "message": f"decide: {f}"}
        for f in auth.incomplete
    ]
    return out


class Toolbox:
    def __init__(self, ctx: Ctx, tracer: Tracer):
        self.ctx = ctx
        self.tracer = tracer
        self.action: dict[str, Any] | None = None

    async def run(self, name: str, raw_args: dict[str, Any]) -> str:
        """Run one tool call and return the JSON string the model will read."""
        async with self.tracer.span("tool", name, input=raw_args) as sp:
            try:
                model = ARG_MODELS.get(name)
                if model is None:
                    out: dict[str, Any] = {"error": f"unknown tool {name}"}
                else:
                    args = model.model_validate(raw_args)
                    if name in ACTION_TOOLS and self.action is not None:
                        out = {
                            "error": "an action was already chosen this turn; do not call another"
                        }
                    else:
                        out = await getattr(self, f"_{name}")(args)
            except (ValidationError, ValueError, ArithmeticError, TypeError) as exc:
                out = {"error": f"invalid arguments: {str(exc)[:400]}"}
            sp.output = out
        return json.dumps(jsonable(out))

    # ---- read tools -----------------------------------------------------------------
    async def _get_creator_profile(self, _args) -> dict[str, Any]:
        p, rules = self.ctx.profile, self.ctx.profile.rules
        return {
            "creator": self.ctx.creator_name,
            "audience": p.audience,
            "voice": p.voice,
            "today": self.ctx.today.isoformat(),
            "rate_card": [
                {
                    "key": i.key,
                    "label": i.label,
                    "list_price": _money(i.list_price),
                    "floor_internal": _money(i.floor),
                    "needs_creator_approval": i.needs_approval,
                }
                for i in p.rate_card
            ],
            "usage": {
                "rate_pct_per_30_days": str(rules.usage.rate_pct),
                "max_days": rules.usage.max_days,
            },
            "exclusivity": {
                "rate_pct_per_30_days": str(rules.exclusivity.rate_pct),
                "max_days": rules.exclusivity.max_days,
            },
            "bundle": rules.bundle.model_dump(mode="json") if rules.bundle else None,
            "max_payment_net_days": rules.max_net_days,
            "blocked_categories": rules.blocked_categories,
            "needs_approval_categories": rules.approval_categories,
            "min_lead_days": rules.min_lead_days,
            "content_languages": rules.content_languages,
            "notes": rules.notes,
            "standard_terms": p.standard_terms.items,
            "active_commitments": [
                {
                    "brand": c.brand,
                    "category": c.category,
                    "until": c.ends_on.isoformat(),
                    "exclusive": c.exclusive,
                }
                for c in self.ctx.commitments
            ],
            "category_vocabulary": vocabulary(p, [c.category for c in self.ctx.commitments]),
        }

    async def _price_terms(self, a) -> dict[str, Any]:
        profile = self.ctx.profile
        lines = [Line(key=x.key, quantity=max(1, x.quantity)) for x in a.lines]
        rng = content_range(profile, lines)
        bundle = bundle_fee(profile, lines)
        fee = (
            _strict_money(a.content_fee)
            if a.content_fee
            else (bundle if a.apply_bundle and bundle else rng.list_total)
        )
        terms = Terms(
            lines=lines,
            content_fee=fee,
            usage=Surcharge(status=Presence.REQUESTED, days=a.usage_days)
            if a.usage_days
            else Surcharge(status=Presence.NONE),
            exclusivity=Surcharge(status=Presence.REQUESTED, days=a.exclusivity_days)
            if a.exclusivity_days
            else Surcharge(status=Presence.NONE),
        )
        q = quote(fill_surcharges(terms, profile), profile)
        return {
            "list_content": _money(q.list_content),
            "floor_content_internal": _money(q.floor_content),
            "bundle_content_fee": _money(bundle),
            "content_fee": _money(q.content_fee),
            "usage_fee": _money(q.usage_fee),
            "exclusivity_fee": _money(q.exclusivity_fee),
            "total": _money(q.total),
            "lowest_acceptable_total_internal": _money(q.minimum_total),
            "unpriced_deliverables": q.unpriced,
        }

    def _build(self, draft) -> Terms:
        return fill_surcharges(draft_to_terms(draft), self.ctx.profile)

    async def _check_terms(self, a) -> dict[str, Any]:
        terms = self._build(a.terms)
        auth = authorize(
            terms, self.ctx.profile, self.ctx.commitments, self.ctx.approvals, self.ctx.today
        )
        return {"ok": auth.ok, "problems": _problems(auth), "total": _money(terms.total())}

    # ---- action tools (each ends the turn) ------------------------------------------
    async def _propose_terms(self, a) -> dict[str, Any]:
        terms = self._build(a.terms)
        auth = authorize(
            terms, self.ctx.profile, self.ctx.commitments, self.ctx.approvals, self.ctx.today
        )
        if not auth.ok:
            return {
                "staged": False,
                "problems": _problems(auth),
                "hint": "Adjust to stay within the rules, ask the brand for what is missing, "
                "decline if blocked, or escalate_to_creator if this is worth an exception.",
            }
        brand_cat = self.ctx.brand_terms.category if self.ctx.brand_terms else None
        if brand_cat and (not terms.category or canon(terms.category) != canon(brand_cat)):
            return {
                "staged": False,
                "problems": [
                    {
                        "code": "category_mismatch",
                        "message": f"The offer's category must be the brand's own category "
                        f"({brand_cat}). Do not re-file it under a different one.",
                    }
                ],
            }
        if self.ctx.brand_terms and brand_is_strictly_better(self.ctx.brand_terms, terms):
            return {
                "staged": False,
                "problems": [
                    {
                        "code": "worse_than_brand_offer",
                        "message": "Brand already offers better terms; offer at least that.",
                    }
                ],
            }
        prev = self.ctx.offer_terms
        if (
            prev is not None
            and prev.content_fee is not None
            and terms.content_fee is not None
            and terms.content_fee < prev.content_fee
            and terms.net_days is not None
            and prev.net_days is not None
            and terms.net_days > prev.net_days
        ):
            return {
                "staged": False,
                "problems": [
                    {
                        "code": "two_concessions",
                        "message": "One concession per move: you lowered the fee AND lengthened "
                        "payment. Keep the previous payment terms, or trade the payment terms "
                        "for keeping the fee, not both.",
                    }
                ],
            }
        if (
            prev is not None
            and not self.ctx.brand_moved
            and prev.content_fee is not None
            and terms.content_fee is not None
            and terms.content_fee < prev.content_fee
        ):
            return {
                "staged": False,
                "problems": [
                    {
                        "code": "brand_has_not_moved",
                        "message": "The brand has not changed its terms since our last offer, "
                        "so do not lower the fee (that is negotiating against yourself). Hold "
                        "the current offer and give a reason, ask what they can move on, or "
                        "offer a different scope.",
                    }
                ],
            }
        self.action = {
            "type": "propose",
            "terms": terms.model_dump(mode="json"),
            "rationale": a.rationale,
        }
        return {"staged": True, "total": _money(terms.total())}

    async def _escalate_to_creator(self, a) -> dict[str, Any]:
        proposal = None
        if a.proposal:
            terms = self._build(a.proposal)
            if not approvable(terms, self.ctx.profile, self.ctx.commitments, self.ctx.today):
                return {
                    "staged": False,
                    "problems": [
                        "This proposal hits one of the creator's hard blocks or leaves fields "
                        "undecided, so there is nothing exact for the creator to approve. "
                        "Decide every field (ask_brand for missing dates), "
                        "decline if it is blocked, or send "
                        "proposal=null to ask the creator to supply the terms."
                    ],
                }
            proposal = terms.model_dump(mode="json")
        self.action = {
            "type": "escalate",
            "reason": a.reason,
            "recommendation": a.recommendation,
            "brand_quote": a.brand_quote,
            "proposal": proposal,
        }
        return {"staged": True}

    async def _decline(self, a) -> dict[str, Any]:
        self.action = {"type": "decline", "reason": a.reason, "reopen_after": a.reopen_after}
        return {"staged": True}

    def _only_optional_facts_missing(self, missing: list[str]) -> bool:
        """True when scope, budget and category are known and what is being asked for (the date,
        ads) is not needed to make a checked offer: no lead-time rule and no commitment in the
        brand's category that a date could clash with."""
        bt, ctx = self.ctx.brand_terms, self.ctx
        if not (bt and bt.lines and bt.content_fee is not None and bt.category):
            return False
        if ctx.profile.rules.min_lead_days is not None:
            return False
        asks_exclusivity = bt.exclusivity.status == Presence.REQUESTED
        locked = {
            c
            for x in ctx.commitments
            if x.exclusive or asks_exclusivity
            for c in lineage(x.category)
        }
        if lineage(bt.category) & locked:
            return False
        words = r"date|go[- ]?live|timing|when|launch|schedule"
        if ctx.offer_id is None:  # before any offer, "will you run ads?" can wait for the card
            words += r"|ads?\b|usage|whitelist|paid|payment|net\b|terms|exclusiv"
        optional = re.compile(words, re.I)
        return bool(missing) and all(optional.search(m) for m in missing)

    async def _ask_brand(self, a) -> dict[str, Any]:
        if self._only_optional_facts_missing(a.missing):
            return {
                "staged": False,
                "error": "Do not ask yet: scope and budget are known and the date is not needed "
                "for a priced offer. Call propose_terms now (usage none, go_live null); the "
                "offer message asks for the date.",
            }
        self.action = {"type": "ask", "missing": a.missing, "note": a.note}
        return {"staged": True}


def preview_violations(terms: Terms, ctx: Ctx):
    """Violations for a proposal (for the creator's escalation card)."""
    return evaluate(terms, ctx.profile, ctx.commitments, ctx.today).violations
