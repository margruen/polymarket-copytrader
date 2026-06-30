"""Market-category gating.

Copy-trading edge only exists where the source has analytical/insider edge —
politics, economics, crypto, etc. Sports outcomes are ~random with no durable
edge, so those markets are excluded. Gating is by Polymarket market tags.
"""


def parse_categories(value: str) -> frozenset[str]:
    """Parse a comma-separated env string into a lowercased category set."""
    return frozenset(p.strip().lower() for p in (value or "").split(",") if p.strip())


def category_blocked(tags: list[str], exclude: frozenset[str]) -> bool:
    """True if any of the market's tags is in the excluded category set."""
    if not exclude:
        return False
    return any((t or "").lower() in exclude for t in tags)
