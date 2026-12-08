"""Brand categories: a closed vocabulary with aliases, resolved in code.

The LLM is asked to pick from the vocabulary, but rule 5.1 must not depend on it getting
the exact string right. So matching is done here, fail-closed: a category the system does
not recognise is never silently allowed (see policy.CATEGORY_UNVERIFIED).
"""

from app.domain.profile import ProfileData


def key(text: str) -> str:
    """Normal form used for every comparison: case, spacing, hyphens and underscores."""
    return " ".join(text.casefold().replace("-", " ").replace("_", " ").split())


# alias -> canonical (both in `key` form)
_ALIAS_GROUPS: dict[str, list[str]] = {
    "alcohol": [
        "alcohol",
        "beer",
        "wine",
        "spirits",
        "liquor",
        "whiskey",
        "vodka",
        "tequila",
        "cocktails",
        "alcoholic beverages",
    ],
    "betting": [
        "betting",
        "betting and casinos",
        "casino",
        "casinos",
        "gambling",
        "sportsbook",
        "sports betting",
        "online casino",
        "poker",
        "lottery",
    ],
    "fast food": [
        "fast food",
        "fast food restaurant",
        "burgers",
        "burger chain",
        "quick service restaurant",
    ],
    "weight loss supplements": [
        "weight loss supplements",
        "weight loss supplement",
        "weight loss",
        "diet pills",
        "fat burners",
        "slimming supplements",
        "appetite suppressants",
    ],
    "dietary supplement": [
        "dietary supplement",
        "dietary supplements",
        "supplement",
        "supplements",
        "vitamins",
        "protein powder",
        "protein supplements",
        "nutritional supplements",
    ],
    "crypto / trading": [
        "crypto / trading",
        "crypto",
        "cryptocurrency",
        "trading",
        "forex",
        "crypto exchange",
        "stock trading",
        "nft",
        "nfts",
        "binary options",
    ],
    "payday loans": [
        "payday loans",
        "payday loan",
        "cash advance",
        "short term loans",
        "high interest loans",
    ],
    "sports drinks": [
        "sports drinks",
        "sports drink",
        "sports beverages",
        "sports beverage",
        "isotonic beverages",
        "isotonic drinks",
        "hydration drinks",
        "electrolyte drinks",
        "energy drinks",
    ],
    "gaming peripherals": [
        "gaming peripherals",
        "gaming gear",
        "gaming keyboards",
        "gaming mice",
        "gaming mouse",
        "gaming headsets",
        "keyboards",
        "mice",
        "peripherals",
    ],
}
ALIASES: dict[str, str] = {
    key(a): canon for canon, aliases in _ALIAS_GROUPS.items() for a in aliases
}

# A category is also every category above it ("weight loss supplements" is a dietary supplement).
PARENTS: dict[str, frozenset[str]] = {
    "weight loss supplements": frozenset({"dietary supplement"}),
    # A brand filed under a broad hardware label may well sell gaming peripherals: treat the
    # broad labels as overlapping an active "gaming peripherals" exclusivity (conservative).
    "gaming peripherals": frozenset(
        {"hardware", "electronics", "consumer electronics", "pc components"}
    ),
}

# Ordinary categories that are known and carry no rule by themselves.
SAFE: frozenset[str] = frozenset(
    key(c)
    for c in [
        "skincare",
        "beauty",
        "cosmetics",
        "fashion",
        "apparel",
        "sportswear",
        "footwear",
        "jewelry",
        "software",
        "saas",
        "apps",
        "mobile apps",
        "food delivery apps",
        "technology",
        "consumer electronics",
        "electronics",
        "hardware",
        "pc components",
        "gaming",
        "video games",
        "streaming",
        "education",
        "courses",
        "travel",
        "home",
        "furniture",
        "fitness equipment",
        "fitness apps",
        "packaged food",
        "groceries",
        "wellness apps",
        "automotive",
        "pets",
        "books",
        "publishing",
        "finance apps",
        "banking",
    ]
)


def canon(text: str) -> str:
    k = key(text)
    return ALIASES.get(k, k)


def lineage(text: str) -> frozenset[str]:
    """The category plus everything it is a kind of."""
    c = canon(text)
    return frozenset({c}) | PARENTS.get(c, frozenset())


def vocabulary(profile: ProfileData, extra: list[str] | None = None) -> list[str]:
    """Categories the model may choose from for this creator (sorted, canonical)."""
    names = set(SAFE)
    names |= {canon(c) for c in profile.rules.blocked_categories}
    names |= {canon(c) for c in profile.rules.approval_categories}
    names |= {canon(c) for c in extra or []}
    return sorted(names)
