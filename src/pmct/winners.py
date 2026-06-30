from dataclasses import dataclass


@dataclass
class Candidate:
    address: str
    correct_markets: int   # full-window distinct correct markets
    edge_score: float      # full-window edge-weighted score
    holdout_score: float


def score_consistency(
    calls: list[tuple], split_ts: str, *, min_train_markets: int,
    min_holdout_markets: int, min_holdout: float,
) -> tuple[list["Candidate"], int]:
    """calls: (address, market_id, resolution_ts, entry_price). resolution_ts and
    split_ts are ISO strings compared lexically (sortable). Returns
    (survivors ranked by full-window edge desc, inactive_count)."""
    # per account: distinct markets per period with best (lowest) entry price
    acc: dict[str, dict] = {}
    for address, market_id, ts, price in calls:
        a = acc.setdefault(address, {"train": {}, "holdout": {}})
        period = "train" if ts < split_ts else "holdout"
        prev = a[period].get(market_id)
        if prev is None or price < prev:
            a[period][market_id] = price

    def edge(markets: dict) -> float:
        return sum(1.0 - p for p in markets.values())

    survivors, inactive = [], 0
    for address, a in acc.items():
        if len(a["train"]) < min_train_markets:
            continue
        if len(a["holdout"]) < min_holdout_markets:
            inactive += 1            # active in train, silent in holdout — not "wrong"
            continue
        if edge(a["holdout"]) < min_holdout:
            continue                 # active in holdout but edge didn't persist
        full = {**a["train"], **a["holdout"]}
        survivors.append(Candidate(
            address=address, correct_markets=len(full), edge_score=edge(full),
            holdout_score=edge(a["holdout"]),
        ))
    survivors.sort(key=lambda c: c.edge_score, reverse=True)
    return survivors, inactive
