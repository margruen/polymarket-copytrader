from pmct.backtest.engine import CopyRecord
from pmct.backtest.report import (
    aggregate, breakeven_haircut, breakeven_lag, coverage, write_csv)


def _rec(pnl, capital, entry_ts, exit_ts, missed=False):
    return CopyRecord(account="0xA", market_id="m", side="Yes", mode="B",
                      setup="ENTRY", entry_ts=entry_ts, entry_price=0.5,
                      exit_ts=exit_ts, exit_price=1.0, shares=100,
                      capital_usdc=capital, pnl_usdc=pnl, missed=missed)


def test_aggregate_basic_metrics():
    recs = [
        _rec(50, 50, "2026-01-01T00:00:00+00:00", "2026-01-05T00:00:00+00:00"),
        _rec(-50, 50, "2026-02-01T00:00:00+00:00", "2026-02-03T00:00:00+00:00"),
        _rec(0, 0, "x", None, missed=True),
    ]
    m = aggregate(recs)
    assert m["n_copies"] == 2          # misses excluded from copies
    assert m["n_misses"] == 1
    assert m["pnl_usdc"] == 0.0
    assert m["win_rate"] == 0.5
    assert m["total_volume"] == 100.0  # 50 + 50


def test_aggregate_roi_uses_peak_concurrent_capital():
    # two NON-overlapping positions of $50 each -> peak concurrent = 50, not 100
    recs = [
        _rec(25, 50, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00"),
        _rec(25, 50, "2026-03-01T00:00:00+00:00", "2026-03-02T00:00:00+00:00"),
    ]
    m = aggregate(recs)
    assert m["peak_capital"] == 50.0
    assert m["roi"] == (50.0 / 50.0)   # total pnl 50 / peak 50


def test_aggregate_reports_avg_hold_seconds():
    recs = [
        _rec(10, 50, "2026-01-01T00:00:00+00:00", "2026-01-01T01:00:00+00:00"),
    ]
    m = aggregate(recs)
    assert m["avg_hold_seconds"] == 3600.0   # one hour


def test_breakeven_haircut_finds_zero_crossing():
    sweep = {0.00: 40.0, 0.01: 15.0, 0.02: -5.0, 0.03: -30.0}
    assert breakeven_haircut(sweep) == 0.02   # first haircut with pnl <= 0


def test_breakeven_lag_finds_zero_crossing():
    sweep = {0: 40.0, 60: 10.0, 300: -5.0}
    assert breakeven_lag(sweep) == 300


def test_write_csv_emits_one_row_per_cell(tmp_path):
    cells = {
        ("A", "2026-06-01T00:00:00+00:00", 0, 0.0): aggregate(
            [_rec(50, 50, "2026-01-01T00:00:00+00:00", "2026-01-05T00:00:00+00:00")]),
    }
    path = str(tmp_path / "out" / "bt.csv")
    write_csv(cells, path)
    with open(path) as f:
        lines = f.read().strip().splitlines()
    assert lines[0].startswith("mode,split_date,lag,haircut")
    assert len(lines) == 2          # header + one cell
    assert lines[1].startswith("A,2026-06-01T00:00:00+00:00,0,0.0")


def test_coverage_counts_and_volume():
    cov = coverage(
        retained=[("m1", 1000.0), ("m2", 500.0)],
        dropped=[("m3", 50.0)],
    )
    assert cov["n_retained"] == 2 and cov["n_dropped"] == 1
    assert cov["retained_volume"] == 1500.0 and cov["dropped_volume"] == 50.0
