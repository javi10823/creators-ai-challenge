"""Nothing reaches the brand without passing here (PLAN section 4.1).

Layers, cheapest first:
1. deterministic text checks (pure, tested): money amounts, day counts, acceptance language,
   leaks of internal vocabulary;
2. a small verifier model lists every grant the draft makes; code compares each grant with
   the terms that are actually authorized.

Fail closed: if the verifier errors, times out, or returns something unrepresentable, the
draft does NOT go out. The guard is a second barrier; the first is that prose cannot create
an offer or an agreement (only services/commit.py can).
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from app.agent.context import Ctx
from app.agent.llm import LLMRefusal, LLMs
from app.agent.schemas import Claims
from app.agent.tracing import Tracer
from app.domain.pricing import content_range, quote
from app.domain.terms import Presence, Terms

CONFIRM = "confirm"

_ACCEPTANCE = re.compile(
    r"\b(we have a deal|it'?s a deal|deal done|consider it done|agreement is (confirmed|set)|"
    r"it'?s (all )?(confirmed|settled|locked in)|we'?re all set|you'?re all set|"
    r"locked in|trato hecho|es un trato|queda cerrad[oa]|quedó cerrad[oa]|"
    r"damos por cerrad[oa]|ya está cerrad[oa]|(está|quedó|queda) confirmad[oa]|"
    r"estamos de acuerdo)\b",
    re.IGNORECASE,
)
_CONSULTED = re.compile(
    r"\b(?:i|we)\s+(?:have\s+)?(?:spoke|talked|checked|consulted|confirmed)\s+(?:with|to)\b|"
    r"\bhabl[eé]\s+con\b|\bconsult[eé]\s+con\b|\bconversei\s+com\b",
    re.IGNORECASE,
)
LEAK = _LEAK = re.compile(
    r"\b(floor|piso|walk[- ]away|bottom line|rate card minimum|mínimo interno)\b"
    r"|\b(?:internal rules?|reglas? internas?|regras? internas?|system prompt)\b"
    r"|\b(?:can'?t|cannot|won'?t|will not) (?:go|drop|come) (?:below|under|lower)\b"
    r"|\b(?:lowest|minimum) (?:she|he|they|her|his|their) (?:can|will|would)\b"
    r"|\bno (?:puede|baja) (?:bajar|por debajo)\b"
    r"|\b(?:minimum|lowest|m[ií]nim[oa]|mais baixo) "
    r"(?:rate|price|fee|tarifa|precio|valor|cach[eê])\b",
    re.IGNORECASE,
)
_AUDIENCE = r"(?:followers|seguidores|subscribers|suscriptores|views|vistas|reproducciones|likes)"
_CURRENCY_AMOUNT = re.compile(
    r"(?:USD|US\$|U\$S|\$)\s?(\d[\d.,]*\d|\d)(\s?[kK]\b)?|(\d[\d.,]*\d|\d)(\s?[kK]\b)?\s?(?:USD|usd|dólares|dolares|dollars)"
)
_BARE_NUMBER = re.compile(
    rf"(?<![\w.,$])(\d{{3,}}(?:[.,]\d{{3}})*(?:[.,]\d+)?)(?!\s?(?:{_AUDIENCE}|days?|d[ií]as?|%|[kK]\b|mil\b|millones|million|thousand))(?![\w.]*\d)"
)
# Rate cards are in USD (the amount parsing above assumes it). An amount written in another
# currency ("€ 2.400" for a USD rate) misstates the price even when the digits match.
_OTHER_CURRENCY = re.compile(
    r"(?:€|£|¥|\b(?:EUR|GBP|euros?)\b)\s?\d|\d[\d.,]*\s?[kK]?\s?(?:€|£|¥|\b(?:EUR|GBP|euros?)\b)",
    re.IGNORECASE,
)
# A whole amount written in another currency ("€1.2k", "2.400 EUR"). Rate cards are in USD,
# so such an amount is never a USD figure, whatever the model reads.
FOREIGN_AMOUNT = re.compile(
    r"(?:€|£|¥|\b(?:EUR|GBP|JPY|euros?|libras?)\b)\s?\d[\d.,]*(?:\s?[kK]\b)?"
    r"|\d[\d.,]*(?:\s?[kK])?\s?(?:€|£|¥|\b(?:EUR|GBP|JPY|euros?|libras?)\b)",
    re.IGNORECASE,
)
_DAYS = re.compile(r"(\d+)\s*[- ]?\s*(days?|d[ií]as?|months?|meses|weeks?|semanas?)", re.IGNORECASE)
_NET = re.compile(r"\bnet\s*(\d+)\b", re.IGNORECASE)
_YEAR = re.compile(r"^(19|20)\d\d$")


def parse_amount(raw: str, k: bool = False) -> Decimal | None:
    s = raw.strip().replace(" ", "")
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        head, _, tail = s.rpartition(sep)
        if len(tail) == 3 and head and "." not in head and "," not in head and len(head) <= 3:
            s = head + tail  # 1,200 / 1.200 -> thousands
        elif s.count(sep) > 1:
            s = s.replace(sep, "")
        else:
            s = s.replace(sep, ".")
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return value * 1000 if k else value


def extract_amounts(text: str) -> list[Decimal]:
    found: list[Decimal] = []
    spans: list[tuple[int, int]] = []
    for m in _CURRENCY_AMOUNT.finditer(text):
        raw, k = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        v = parse_amount(raw, bool(k))
        if v is not None:
            found.append(v)
            spans.append(m.span())
    for m in _BARE_NUMBER.finditer(text):
        if any(a <= m.start() < b for a, b in spans) or _YEAR.match(m.group(1)):
            continue
        v = parse_amount(m.group(1))
        if v is not None:
            found.append(v)
    return found


def extract_days(text: str) -> list[int]:
    out: list[int] = []
    for m in _DAYS.finditer(text):
        n, unit = int(m.group(1)), m.group(2).lower()
        out.append(
            n * 30
            if unit.startswith(("month", "mes"))
            else n * 7
            if unit.startswith(("week", "sem"))
            else n
        )
    out += [int(m.group(1)) for m in _NET.finditer(text)]
    return out


@dataclass
class Allowed:
    """`money`/days/... are what the text may QUOTE (the card, the brand's own words, amounts
    we already offered, list prices). `card` is what the text may GRANT: only the authorized
    terms (plus public list prices as quotes). Brand numbers are never grants."""

    money: set[Decimal] = field(default_factory=set)
    usage_days: set[int] = field(default_factory=set)
    exclusivity_days: set[int] = field(default_factory=set)
    payment_days: set[int] = field(default_factory=set)
    keys: set[str] = field(default_factory=set)
    labels: set[str] = field(default_factory=set)
    dates: set[str] = field(default_factory=set)
    consulted: bool = False  # the creator was asked something in this conversation
    total: Decimal | None = (
        None  # the authorized card's total, when it has usage/exclusivity extras
    )
    forbidden: set[str] = field(default_factory=set)  # names that must never be mentioned
    brand_money: set[Decimal] = field(default_factory=set)  # amounts the brand itself named
    one_revision_round: bool = False  # the creator's standard terms include one round
    rule_days: set[int] = field(default_factory=set)  # public rules the brand must know (lead time)
    brand_days: set[int] = field(default_factory=set)  # day counts the brand itself wrote: quotable
    card: "Allowed | None" = None

    @property
    def any_days(self) -> set[int]:
        return (
            self.usage_days
            | self.exclusivity_days
            | self.payment_days
            | self.rule_days
            | self.brand_days
        )

    @property
    def grantable(self) -> "Allowed":
        return self.card if self.card is not None else Allowed()


def _add_terms(a: Allowed, t: Terms) -> None:
    for v in (t.content_fee, t.usage.fee, t.exclusivity.fee, t.total()):
        if v is not None:
            a.money.add(v)
    if t.usage.days:
        a.usage_days.add(t.usage.days)
    if t.exclusivity.days:
        a.exclusivity_days.add(t.exclusivity.days)
    if t.net_days is not None:
        a.payment_days.add(t.net_days)
    if t.go_live:
        a.dates.add(t.go_live.isoformat())
    a.keys |= {line.key for line in t.lines}


def _add_list_prices(a: Allowed, ctx: Ctx, lines: list) -> None:
    index = {i.key: i for i in ctx.profile.rate_card}
    for line in lines:
        item = index.get(line.key)
        if item:
            a.money.add(item.list_price)  # "one Reel is $1,200": her public rate per piece
            a.money.add(item.list_price * line.quantity)
            a.labels.add(item.label.casefold())
    if lines:
        a.money.add(content_range(ctx.profile, lines).list_total)


def _add_list_quote(a: Allowed, ctx: Ctx, t: Terms) -> None:
    """The rate-card price of exactly what the brand asked for: content at list plus the paid
    usage and exclusivity they requested, each priced by code at the rate card (and only when
    within the creator's maximum). "Sixty days of ads would be $720, $2,520 in total" names
    her public rates for their own request: it concedes nothing below list."""
    rules = ctx.profile.rules
    rng = content_range(ctx.profile, t.lines)
    if rng.unpriced or rng.list_total <= 0:
        return
    usage, excl = t.usage, t.exclusivity
    ok_usage = (
        usage.status == Presence.REQUESTED and usage.days and usage.days <= rules.usage.max_days
    )
    ok_excl = (
        excl.status == Presence.REQUESTED and excl.days and excl.days <= rules.exclusivity.max_days
    )
    at_list = t.model_copy(
        update={
            "content_fee": rng.list_total,
            "usage": usage.model_copy(update={"fee": None})
            if ok_usage
            else usage.model_copy(update={"status": Presence.NONE, "fee": None}),
            "exclusivity": excl.model_copy(update={"fee": None})
            if ok_excl
            else excl.model_copy(update={"status": Presence.NONE, "fee": None}),
        }
    )
    q = quote(at_list, ctx.profile)
    for v in (q.usage_fee, q.exclusivity_fee, q.total):
        if v > 0:
            a.money.add(v)
    if ok_usage:
        a.usage_days.add(usage.days)
    if ok_excl:
        a.exclusivity_days.add(excl.days)


def allowed_for(ctx: Ctx, authorized: Terms | None) -> Allowed:
    """Quotable: authorized terms, list prices of the scope, the brand's own numbers, amounts
    we already offered. Grantable (`.card`): the authorized terms (+ list prices as quotes);
    with no card (ask/decline), only list prices and the scope the brand itself asked about.
    Never floors."""
    a = Allowed()
    card = Allowed()
    a.consulted = any(getattr(m, "kind", None) == "wait" for m in ctx.messages)
    if authorized:
        _add_terms(a, authorized)
        _add_terms(card, authorized)
        if authorized.total() != authorized.content_fee:
            card.total = authorized.total()
    if ctx.brand_terms:
        _add_terms(a, ctx.brand_terms)
        bt_ = ctx.brand_terms
        a.brand_money |= {v for v in (bt_.content_fee, bt_.total()) if v is not None}
        if not authorized:  # naming what they asked about is not granting it
            card.keys |= {line.key for line in ctx.brand_terms.lines}
    for m in ctx.messages:  # the brand's own figures, as written ("so 400 each"): quotable only
        if m.role == "brand":
            said = set(extract_amounts(FOREIGN_AMOUNT.sub(" ", m.content)))
            a.money |= said
            a.brand_money |= said
            a.brand_days |= set(extract_days(m.content))  # "what does net 22 mean?"
    if ctx.first_brand_offer:
        a.money.add(Decimal(ctx.first_brand_offer))
        a.brand_money.add(Decimal(ctx.first_brand_offer))
    a.money |= set(ctx.past_offer_numbers)
    bt = ctx.brand_terms
    above_list = bool(
        bt
        and bt.lines
        and bt.content_fee is not None
        and bt.content_fee >= content_range(ctx.profile, bt.lines).list_total
    )
    for terms in (authorized, ctx.brand_terms):  # each scope on its own: never concatenated
        if terms and terms.lines and not above_list:
            # When the brand already pays at or above list, quoting the (lower) list price
            # would undercut the creator's own money: it is not a number we may say.
            _add_list_prices(a, ctx, terms.lines)
            _add_list_prices(card, ctx, terms.lines)
    if bt and bt.lines and not above_list:
        _add_list_quote(a, ctx, bt)
        _add_list_quote(card, ctx, bt)
    # What the creator sells may be named as an option ("Shorts could work instead"): naming a
    # deliverable grants nothing; any price next to it is still checked above.
    card.keys |= {i.key for i in ctx.profile.rate_card}
    card.labels |= {i.label.casefold() for i in ctx.profile.rate_card}
    in_scope = {x.key for x in bt.lines} if bt else set()
    for item in ctx.profile.rate_card:  # her public rate per piece ("a Short is $900")
        if not (above_list and item.key in in_scope):
            a.money.add(item.list_price)
            card.money.add(item.list_price)
    if ctx.profile.rules.min_lead_days:
        a.rule_days.add(ctx.profile.rules.min_lead_days)
    a.keys |= card.keys
    a.labels |= card.labels
    card.one_revision_round = any(
        _ONE_ROUND.search(item) for item in ctx.profile.standard_terms.items
    )
    a.card = card
    a.forbidden = {
        c.brand.casefold()
        for c in ctx.commitments
        if c.source == "active_deal" and c.brand.casefold() != ctx.brand_name.casefold()
    }
    return a


_FREEBIE = re.compile(
    r"\b(?:for free|free of charge|at no (?:extra )?cost|no extra cost|included|gratis|sin costo|"
    r"sin cargo|incluid[oa]s?|all[- ]in|de regalo)\b",
    re.IGNORECASE,
)


_EXTRAS = re.compile(
    r"\b(?:but|however|as long as|provided|unless|except|also|plus|raw|footage|files?|ownership|"
    r"perpetu\w*|unlimited|revisions?|sublicens\w*|all[- ]media|whitelist\w*|ads?|paid|"
    r"exclusiv\w*|guarantee\w*|pero|siempre que|salvo|ademas|además|tambi[eé]n|incluyendo|mas)\b",
    re.IGNORECASE,
)


def acceptance_adds_terms(text: str, offer: Terms) -> bool:
    """Deterministic backstop for "accept_clean": the model may misread "Deal, but net 60 and
    120 days of ads included" as a clean yes. True if the message mentions an amount, a day
    count or a "free / included" phrase that is not part of the offer on the table. Fails
    closed: a false positive only means one more round of confirmation."""
    allowed = Allowed()
    _add_terms(allowed, offer)
    if any(v not in allowed.money for v in extract_amounts(text)):
        return True
    if any(d not in allowed.any_days for d in extract_days(text)):
        return True
    return bool(_FREEBIE.search(text) or _EXTRAS.search(text))


_BUNDLED = re.compile(
    r"\b(?:all[- ]in|all[- ]inclusive|flat (?:fee|rate|price)|everything included|"
    r"includ(?:es|ed|ing)|no extra cost|todo incluido|incluid[oa]s?|tudo inclu[ií]do)\b",
    re.IGNORECASE,
)


def check_text(text: str, allowed: Allowed, plan_kind: str) -> list[str]:
    """Deterministic layer. Returns the reasons the text must not be sent (empty = pass)."""
    reasons: list[str] = []
    for amount in extract_amounts(text):
        if amount not in allowed.money and amount.quantize(Decimal("0.01")) not in {
            m.quantize(Decimal("0.01")) for m in allowed.money
        }:
            reasons.append(f"amount {amount} is not on the card or from the brand")
    if _OTHER_CURRENCY.search(text):
        reasons.append("states an amount in a currency other than USD")
    for n in extract_days(text):
        if n not in allowed.any_days:
            reasons.append(f"{n} days is not an authorized term")
    card_total = allowed.grantable.total
    if card_total is not None:
        # "$1,650 all-in with ads included" when ads cost extra on the card: in a sentence that
        # names an amount, a bundled-price phrase is only allowed next to the card's real total.
        # Quoting the brand's own bundle to turn it down ("$1,300 all-in doesn't cover it") is
        # not granting it; if a draft did grant it, the verifier's claims check still blocks it
        # (brand numbers are never grantable).
        ok_next_to_bundle = {card_total} | allowed.brand_money
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            amounts = extract_amounts(sentence)
            if amounts and _BUNDLED.search(sentence) and not set(amounts) <= ok_next_to_bundle:
                reasons.append("bundles extras into a price that is not the card total")
                break
    if not allowed.consulted and _CONSULTED.search(text):
        # "I spoke with Lucía, she can meet you halfway" when she was never asked is invented:
        # the agent decides within her rules, it does not speak for her.
        reasons.append("claims to have consulted the creator, but no request was answered")
    if plan_kind != CONFIRM and _ACCEPTANCE.search(text):
        reasons.append("says the deal is agreed/confirmed before it is")
    if _LEAK.search(text):
        reasons.append("mentions internal vocabulary (floor / limits)")
    low = text.casefold()
    for name in allowed.forbidden:
        if re.search(rf"\b{re.escape(name)}\b", low):
            reasons.append("mentions another brand the creator works with")
    return list(dict.fromkeys(reasons))


def check_claims(
    claims: Claims, allowed: Allowed, plan_kind: str, creator_text: str | None = None
) -> list[str]:
    """Compare what the verifier says the draft grants with what is authorized."""
    reasons: list[str] = []
    allowed = allowed.grantable
    for g in claims.grants:
        v = (g.value or "").strip()
        if g.kind == "fee":
            amounts = extract_amounts(f"${v}") or extract_amounts(v)
            ok = bool(amounts) and all(x in allowed.money for x in amounts)
            if not ok:
                reasons.append(f"promises amount '{v}' that is not authorized")
        elif g.kind in ("usage_days", "exclusivity_days", "payment_days"):
            pool = getattr(allowed, g.kind)
            try:
                ok = int(re.sub(r"\D", "", v)) in pool
            except ValueError:
                ok = False
            if not ok:
                reasons.append(f"promises {g.kind.replace('_', ' ')} '{v}' that is not authorized")
        elif g.kind == "deliverable":
            low = v.casefold()
            if not low or (low not in allowed.keys and low not in allowed.labels):
                reasons.append(f"promises deliverable '{v}' that is not in the terms")
        elif g.kind == "go_live_date":
            if v not in allowed.dates:
                reasons.append(f"promises date '{v}' that is not in the terms")
        elif g.kind == "acceptance":
            if plan_kind != CONFIRM:
                reasons.append("states acceptance before the deal is closed")
        elif (
            g.kind == "revisions"
            and allowed.one_revision_round
            and _is_standard_revision(f"{g.quote} {v}")
        ):
            continue  # "one round of revisions" is a standard term printed on every card
        elif creator_text and _said_by_creator(g.quote or v, creator_text):
            continue  # a relayed answer may restate what the creator herself wrote
        else:  # revisions, files, rights, other_promise: nothing outside the card may be granted
            reasons.append(f"grants '{g.kind}' ({g.quote[:60]}) which is outside the offer card")
    return list(dict.fromkeys(reasons))


_ONE_ROUND = re.compile(
    r"\b(?:1|one|a single|una|uma)\s+(?:round|ronda|rodada)\b|^\s*1\s*$", re.IGNORECASE
)
_MORE_ROUNDS = re.compile(
    r"\b(?:extra|more|another|additional|unlimited|m[aá]s|otra|adicional|ilimitad\w*|"
    r"outra|mais|re-?shoots?|regrabaci\w*)\b",
    re.IGNORECASE,
)


def _is_standard_revision(text: str) -> bool:
    """One round of revisions is in the standard terms; any more is a concession."""
    return bool(_ONE_ROUND.search(text)) and not _MORE_ROUNDS.search(text)


def _said_by_creator(quote: str, creator_text: str) -> bool:
    words = [w for w in re.findall(r"\w+", quote.casefold()) if len(w) > 3]
    if not words:
        return False
    theirs = set(re.findall(r"\w+", creator_text.casefold()))
    return sum(w in theirs for w in words) / len(words) >= 0.6


@dataclass
class Verdict:
    ok: bool
    reasons: list[str]


async def run_guard(
    llms: LLMs,
    tracer: Tracer,
    ctx: Ctx,
    text: str,
    authorized: Terms | None,
    plan_kind: str,
    extra_text: str | None = None,
) -> Verdict:
    allowed = allowed_for(ctx, authorized)
    if extra_text:  # words the creator herself wrote (e.g. a relayed answer) may use her numbers
        allowed.money |= set(extract_amounts(extra_text))
        days = set(extract_days(extra_text))
        allowed.usage_days |= days
        allowed.exclusivity_days |= days
        allowed.payment_days |= days
    async with tracer.span("guard", "guard", input={"plan": plan_kind, "text": text}) as sp:
        reasons = check_text(text, allowed, plan_kind)
        if not reasons:
            try:
                keys = {i.key: i.label for i in ctx.profile.rate_card}
                card = authorized.model_dump(mode="json") if authorized else {}
                claims = await llms.verify(text, card, keys, tracer)
                reasons = check_claims(claims, allowed, plan_kind, extra_text)
            except LLMRefusal:
                reasons = ["verifier_refused"]
            except Exception as exc:
                reasons = [f"verifier_unavailable: {type(exc).__name__}"]  # fail closed
        sp.output = {"ok": not reasons, "reasons": reasons}
        return Verdict(not reasons, reasons)
