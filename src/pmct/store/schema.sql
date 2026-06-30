CREATE TABLE IF NOT EXISTS accounts (
    address     TEXT PRIMARY KEY,
    first_seen  TEXT NOT NULL,
    source      TEXT NOT NULL            -- 'leaderboard' | 'large_trade' | 'winner'
);

CREATE TABLE IF NOT EXISTS account_scores (
    address           TEXT NOT NULL,
    window            TEXT NOT NULL,
    resolved_win_rate REAL,
    roi               REAL,
    n_resolved        INTEGER,
    recency_pnl       REAL,
    rank              INTEGER,
    scored_at         TEXT NOT NULL,
    PRIMARY KEY (address, window, scored_at)
);

CREATE TABLE IF NOT EXISTS tracked (
    address   TEXT PRIMARY KEY,
    active    INTEGER NOT NULL DEFAULT 1,
    pinned    INTEGER NOT NULL DEFAULT 0,
    excluded  INTEGER NOT NULL DEFAULT 0,
    added_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_trades (
    address    TEXT NOT NULL,
    trade_id   TEXT PRIMARY KEY,
    market_id  TEXT NOT NULL,
    side       TEXT NOT NULL,
    action     TEXT NOT NULL,           -- BUY|SELL|REDEEM|MERGE|SPLIT
    size       REAL NOT NULL,
    price      REAL,
    ts         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watcher_cursor (
    address       TEXT PRIMARY KEY,
    last_trade_id TEXT,
    last_ts       TEXT
);

CREATE TABLE IF NOT EXISTS position_snapshots (
    address     TEXT NOT NULL,
    market_id   TEXT NOT NULL,
    side        TEXT NOT NULL,
    size        REAL NOT NULL,
    snapshot_at TEXT NOT NULL,
    PRIMARY KEY (address, market_id, side)
);

CREATE TABLE IF NOT EXISTS signals (
    id                TEXT PRIMARY KEY,
    type              TEXT NOT NULL,    -- ENTRY|ADD_HELD|PARTIAL_EXIT_HELD|EXIT_HELD
    source_address    TEXT NOT NULL,
    market_id         TEXT NOT NULL,
    side              TEXT NOT NULL,
    source_trade_id   TEXT UNIQUE,
    source_size       REAL,
    price             REAL,
    consensus_n       INTEGER DEFAULT 0,
    proposed_shares   REAL,
    proposed_size_usdc REAL,
    nonce             TEXT,
    status            TEXT NOT NULL,    -- pending|approved|rejected|executing|executed|failed|halted
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS copied_positions (
    market_id      TEXT NOT NULL,
    side           TEXT NOT NULL,
    source_address TEXT NOT NULL,
    copy_ratio     REAL NOT NULL,
    shares         REAL NOT NULL,
    size_usdc      REAL NOT NULL,
    entry_price    REAL NOT NULL,
    opened_at      TEXT NOT NULL,
    status         TEXT NOT NULL,       -- open|settled|closed
    won            INTEGER,             -- 1/0 once settled at resolution (else NULL)
    realized_pnl   REAL,                -- USDC realized at settlement (else NULL)
    PRIMARY KEY (market_id, side)
);

CREATE TABLE IF NOT EXISTS executions (
    id         TEXT PRIMARY KEY,
    signal_id  TEXT,
    mode       TEXT NOT NULL,           -- paper|live
    action     TEXT NOT NULL,           -- BUY|SELL|REDEEM
    shares     REAL,
    size_usdc  REAL,
    price      REAL,
    order_id   TEXT,
    result     TEXT NOT NULL,           -- filled|partial|failed|halted
    ts         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_titles (
    market_id TEXT PRIMARY KEY,    -- conditionId
    title     TEXT NOT NULL        -- human-readable market question
);

CREATE TABLE IF NOT EXISTS winner_stats (
    address         TEXT PRIMARY KEY,
    correct_markets INTEGER NOT NULL,   -- distinct resolved markets called correctly
    edge_score      REAL NOT NULL,      -- full-window edge-weighted score
    holdout_score   REAL,               -- out-of-sample edge score
    updated_at      TEXT NOT NULL
);
