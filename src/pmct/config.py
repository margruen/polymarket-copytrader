from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. All values overridable via PMCT_* env vars or .env."""

    model_config = SettingsConfigDict(
        env_prefix="PMCT_", env_file=".env", extra="ignore"
    )

    # --- mode / safety ---
    mode: Literal["paper", "live"] = "paper"
    max_per_trade_usdc: float = 50.0
    max_daily_usdc: float = 200.0
    max_open_positions: int = 10

    # --- sizing ---
    default_copy_usdc: float = 50.0
    max_slippage_bps: int = 200  # 2% slippage bound on IOC fills

    # --- screener thresholds ---
    # Defaults are tuned PERMISSIVE for the paper-observation phase (surface more
    # signals to evaluate). Tighten min_entry_source_usdc and scorer_min_resolved
    # before going live once you've seen which accounts/signals are worth copying.
    large_trade_min_usdc: float = 1000.0    # discovery: min trade notional to seed a candidate
    large_trade_pages: int = 1              # discovery: pages of /trades to scan (wider pool)
    # category policy (comma-separated tags). include = allow-list (keep ONLY
    # these analytical/insider categories); exclude = block-list.
    include_categories: str = "politics,economy,geopolitics,crypto,business"
    exclude_categories: str = ""
    min_entry_source_usdc: float = 250.0    # ignore source entries below this notional
    consensus_n: int = 2                    # >=N tracked accounts => consensus boost
    scorer_min_resolved: int = 5            # min resolved markets to be rankable
    scorer_min_roi: float = 0.0             # min ROI fraction to be tracked
    scorer_window_days: int = 90            # recency window for secondary PnL

    # --- winners discovery (primary candidate source) ---
    winner_top_n: int = 80               # resolved markets to scan
    winner_scan_pages: int = 3           # pages of the resolved-markets list
    winner_max_pages: int = 15           # /trades pages per market (deeper = earlier, higher-edge buys)
    winner_top_k: int = 50               # tracked candidates kept
    winner_scan_window_days: int = 365   # how far back to scan (durability)
    winner_split_days: int = 120         # train/holdout boundary = now - this
    winner_min_train_markets: int = 3    # min correct calls in train to qualify
    winner_min_holdout_markets: int = 1  # min holdout activity (else 'inactive')
    winner_min_holdout: float = 0.0      # min holdout edge to pass
    discovery_trades_fallback: bool = True  # fall back to /trades if winners empty

    # --- infra ---
    db_path: str = "pmct.db"
    data_api_base: str = "https://data-api.polymarket.com"
    gamma_api_base: str = "https://gamma-api.polymarket.com"
    clob_api_base: str = "https://clob.polymarket.com"
    ntfy_base: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_token: str = ""
    public_base_url: str = ""   # externally-reachable base (e.g. Tailscale) for callbacks

    # --- live key (never logged; only read when mode == live) ---
    private_key: str = ""
