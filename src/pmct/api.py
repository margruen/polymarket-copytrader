import html
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from pmct.store.db import connect
from pmct.store import repo

# --- presentation helpers -------------------------------------------------

def _short(a: str) -> str:
    return f"{a[:6]}…{a[-4:]}" if a and len(a) > 12 else (a or "")


def _meter(p) -> str:
    """A mini implied-probability meter (Polymarket price = probability 0..1)."""
    p = max(0.0, min(1.0, float(p or 0.0)))
    return (
        f"<span class='meter' title='implied probability'>"
        f"<span class='meter-fill' style='width:{p * 100:.0f}%'></span></span>"
        f"<span class='num dim'>{p:.2f}</span>"
    )


def _money(x) -> str:
    x = float(x or 0.0)
    cls = "pos" if x > 0 else ("neg" if x < 0 else "dim")
    sign = "+" if x > 0 else ""
    return f"<span class='num {cls}'>{sign}${abs(x):,.2f}</span>"


def _pct(x) -> str:
    return f"{float(x or 0.0) * 100:.0f}%"


def _t(ts: str) -> str:
    return ts[11:16] if ts and len(ts) >= 16 else (ts or "")


def _age(ts: str, now: datetime) -> str:
    """Relative age (timezone-free for the reader). Source times are UTC."""
    try:
        dt = datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return ts or ""
    sec = max(0.0, (now - dt).total_seconds())
    if sec < 90:
        return f"{int(sec)}s"
    if sec < 5400:
        return f"{int(sec // 60)}m"
    if sec < 172800:
        return f"{int(sec // 3600)}h"
    return f"{int(sec // 86400)}d"


def _winrisk(win: float, risk: float) -> str:
    """Potential outcome of a bet: profit if the side wins, loss if it doesn't."""
    return (f"<span class='num pos'>+${win:,.0f}</span>"
            f"<span class='dim'> / </span>"
            f"<span class='num neg'>−${abs(risk):,.0f}</span>")


def _esc(s) -> str:
    return html.escape(str(s)) if s is not None else ""


def _market_cell(market_id: str, titles: dict) -> str:
    title = titles.get(market_id)
    if title:
        return (f"<div class='mkt'>{_esc(title)}</div>"
                f"<div class='num dim tiny'>{_short(market_id)}</div>")
    return f"<div class='num'>{_short(market_id)}</div>"


_STYLE = """
:root{
  --bg:#0d1117; --panel:#161b22; --panel2:#1b222b; --line:#232a33;
  --txt:#e6edf3; --mut:#8b98a5; --teal:#4cc2c4; --pos:#3fb950;
  --neg:#f85149; --warn:#e3b341; --viol:#a371f7;
  --mono:ui-monospace,"JetBrains Mono","SF Mono",Menlo,Consolas,monospace;
  --sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font-family:var(--sans);
  font-size:13px;line-height:1.4}
.num{font-family:var(--mono);font-variant-numeric:tabular-nums}
.dim{color:var(--mut)} .tiny{font-size:11px}
.pos{color:var(--pos)} .neg{color:var(--neg)} .teal{color:var(--teal)}
/* top bar */
.bar{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:22px;
  padding:12px 20px;background:rgba(13,17,23,.92);backdrop-filter:blur(6px);
  border-bottom:1px solid var(--line)}
.brand{font-family:var(--mono);font-weight:700;letter-spacing:.18em;
  text-transform:uppercase;color:var(--teal);font-size:15px}
.brand small{color:var(--mut);font-weight:400;letter-spacing:.04em;
  text-transform:none;margin-left:8px}
.stats{display:flex;gap:20px;margin-left:auto}
.stat{display:flex;flex-direction:column;line-height:1.1}
.stat b{font-family:var(--mono);font-size:16px}
.stat span{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut)}
.pill{font-family:var(--mono);font-size:11px;padding:3px 9px;border-radius:999px;
  border:1px solid var(--line);letter-spacing:.06em}
.pill.run{color:var(--pos);border-color:#1f6f33} .pill.halt{color:#0d1117;background:var(--neg)}
.pill.mode{color:var(--warn);border-color:#5a4a13}
.pill.con{color:var(--viol);border-color:#3d2b66}
.pill.won{color:var(--pos);border-color:#1f6f33} .pill.lost{color:var(--neg);border-color:#5a2420}
button{font-family:var(--sans);font-size:12px;cursor:pointer;color:var(--txt);
  background:var(--panel2);border:1px solid var(--line);border-radius:6px;padding:5px 11px}
button:hover{border-color:var(--teal)} button:focus-visible{outline:2px solid var(--teal)}
button.app{background:#10331f;border-color:#1f6f33;color:#7ee2a0}
button.app:hover{background:#164a2c}
button.rej{background:#3a1d1b;border-color:#5a2420;color:#f3a6a0}
button.halt{background:#3a1d1b;border-color:#5a2420;color:#f3a6a0}
/* layout */
main{padding:18px 20px;max-width:1280px;margin:0 auto;display:grid;gap:16px}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:900px){.row2{grid-template-columns:1fr}.stats{display:none}}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.panel.hero{border-color:#244;box-shadow:0 0 0 1px rgba(76,194,196,.08)}
.phead{display:flex;align-items:baseline;gap:10px;padding:11px 14px;border-bottom:1px solid var(--line)}
.phead h2{margin:0;font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--mut)}
.phead .ct{margin-left:auto;font-family:var(--mono);color:var(--teal)}
table{width:100%;border-collapse:collapse}
th{font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);
  text-align:left;font-weight:600;padding:8px 14px;border-bottom:1px solid var(--line)}
td{padding:9px 14px;border-bottom:1px solid var(--line);vertical-align:middle}
tr:last-child td{border-bottom:0}
tbody tr:hover{background:var(--panel2)}
td.r,th.r{text-align:right}
.mkt{font-weight:600;max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.side{font-family:var(--mono);color:var(--teal)}
.meter{display:inline-block;width:54px;height:6px;border-radius:3px;background:#0b3a3b;
  vertical-align:middle;margin-right:7px;overflow:hidden}
.meter-fill{display:block;height:100%;background:var(--teal)}
.rank{font-family:var(--mono);color:var(--mut);width:1.5em;display:inline-block}
.empty{padding:20px 14px;color:var(--mut)}
form.inline{display:inline}
"""

_REFRESH_JS = """
async function tick(){
  try{
    const r=await fetch(location.pathname,{headers:{'x-partial':'1'}});
    const t=await r.text();
    const doc=new DOMParser().parseFromString(t,'text/html');
    const fresh=doc.querySelector('#app');
    if(fresh) document.querySelector('#app').replaceWith(fresh);
  }catch(e){}
}
setInterval(tick, 10000);
"""


def create_app(db_path: str, mode: str = "paper",
               default_usdc: float = 50.0) -> FastAPI:
    app = FastAPI(title="pmct")

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/signals/{signal_id}/approve")
    async def approve(signal_id: str, nonce: str, size: float | None = None):
        async with connect(db_path) as db:
            result = await repo.approve_signal(db, signal_id, nonce, size)
            await db.commit()
        if result == "not_found":
            raise HTTPException(status_code=404, detail="unknown signal")
        if result == "bad_nonce":
            raise HTTPException(status_code=403, detail="bad nonce")
        return {"result": result}

    @app.post("/signals/{signal_id}/reject")
    async def reject(signal_id: str, nonce: str):
        async with connect(db_path) as db:
            result = await repo.reject_signal(db, signal_id, nonce)
            await db.commit()
        if result == "not_found":
            raise HTTPException(status_code=404, detail="unknown signal")
        if result == "bad_nonce":
            raise HTTPException(status_code=403, detail="bad nonce")
        return {"result": result}

    @app.get("/", response_class=HTMLResponse)
    async def dashboard():
        async with connect(db_path) as db:
            pending = await repo.list_pending(db)
            halted = await repo.get_halted(db)
            accounts = await repo.account_overview(db)
            settled = await repo.list_settled_copies(db)
            titles = await repo.market_titles(db)
            positions = await db.execute_fetchall(
                "SELECT market_id, side, source_address, shares, size_usdc, "
                "entry_price FROM copied_positions WHERE status='open' "
                "ORDER BY opened_at DESC")
            execs = await db.execute_fetchall(
                "SELECT mode, action, size_usdc, price, result, ts "
                "FROM executions ORDER BY ts DESC LIMIT 25")

        realized_total = sum(c["realized_pnl"] or 0.0 for c in settled)
        now = datetime.now(timezone.utc)

        # --- pending signals (hero) ---
        def _sig_row(s):
            n = s.get("nonce")
            con = (f"<span class='pill con'>{s['consensus_n']}×</span>"
                   if (s["consensus_n"] or 0) >= 2 else "")
            if n:
                sid = s["id"]
                acts = (
                    f"<form class='inline' method='post' "
                    f"action='/ui/signals/{sid}/approve?nonce={n}'>"
                    f"<button class='app'>Approve</button></form> "
                    f"<form class='inline' method='post' "
                    f"action='/ui/signals/{sid}/reject?nonce={n}'>"
                    f"<button class='rej'>Reject</button></form>")
            else:
                acts = "<span class='dim tiny'>sending…</span>"
            # stake = what you'd actually copy (the configured default); the
            # payoff is computed at that stake and this signal's price.
            stake = s.get("proposed_size_usdc") or default_usdc
            p = float(s["price"] or 0.0)
            win = stake * (1 - p) / p if p > 0 else 0.0
            return (
                f"<tr><td>{_market_cell(s['market_id'], titles)}</td>"
                f"<td><span class='side'>{_esc(s['side'])}</span> {con}</td>"
                f"<td class='r'>{_meter(s['price'])}</td>"
                f"<td class='num dim'>{_short(s['source_address'])}</td>"
                f"<td class='r'>{_money(stake)}</td>"
                f"<td class='r'>{_winrisk(win, stake)}</td>"
                f"<td class='num dim'>{_age(s['created_at'], now)}</td>"
                f"<td class='r'>{acts}</td></tr>")
        pending_body = ("".join(_sig_row(s) for s in pending) if pending else
                        "<tr><td colspan=8 class='empty'>No pending signals — "
                        "you're caught up.</td></tr>")

        # --- tracked accounts ---
        def _acct_row(a):
            return (
                f"<tr><td><span class='rank'>{a['rank'] or '–'}</span> "
                f"<span class='num'>{_short(a['address'])}</span></td>"
                f"<td>{_meter(a['resolved_win_rate'])}"
                f"<span class='num dim'> {_pct(a['resolved_win_rate'])}</span></td>"
                f"<td class='r'><span class='num "
                f"{'pos' if (a['roi'] or 0) > 0 else 'neg' if (a['roi'] or 0) < 0 else 'dim'}'>"
                f"{_pct(a['roi'])}</span></td>"
                f"<td class='r num'>{a['n_resolved'] or 0}</td>"
                f"<td class='r num'>{a['n_open']}</td>"
                f"<td class='r num'>{a['settled_wins']}/{a['n_settled']}</td>"
                f"<td class='r'>{_money(a['realized_pnl'])}</td></tr>")
        acct_body = ("".join(_acct_row(a) for a in accounts) if accounts else
                     "<tr><td colspan=7 class='empty'>No tracked accounts yet — "
                     "the scorer runs on the next refresh.</td></tr>")

        # --- open positions ---
        def _pos_row(p):
            m, sd, src, sh, u, ep = p
            # if this side resolves YES you redeem shares*$1; cost u is at risk
            win = float(sh or 0) - float(u or 0)
            return (f"<tr><td>{_market_cell(m, titles)}</td>"
                    f"<td><span class='side'>{_esc(sd)}</span></td>"
                    f"<td class='num dim'>{_short(src)}</td>"
                    f"<td class='r num'>{sh:g}</td>"
                    f"<td class='r'>{_money(u)}</td>"
                    f"<td class='r'>{_winrisk(win, u)}</td>"
                    f"<td class='r'>{_meter(ep)}</td></tr>")
        pos_body = ("".join(_pos_row(p) for p in positions) if positions else
                    "<tr><td colspan=7 class='empty'>No open copies.</td></tr>")

        # --- settled (outcomes) ---
        def _set_row(c):
            pill = ("<span class='pill won'>WON</span>" if c["won"]
                    else "<span class='pill lost'>LOST</span>")
            return (f"<tr><td>{_market_cell(c['market_id'], titles)}</td>"
                    f"<td><span class='side'>{_esc(c['side'])}</span></td>"
                    f"<td>{pill}</td>"
                    f"<td class='r'>{_money(c['realized_pnl'])}</td></tr>")
        set_body = ("".join(_set_row(c) for c in settled) if settled else
                    "<tr><td colspan=4 class='empty'>No resolved copies yet — "
                    "outcomes land here as markets settle.</td></tr>")

        # --- executions ---
        exec_body = ("".join(
            f"<tr><td class='num dim'>{md}</td><td class='num'>{ac}</td>"
            f"<td class='r'>{_money(u)}</td><td class='r num dim'>{pr}</td>"
            f"<td class='num'>{rs}</td><td class='num dim'>{_age(ts, now)}</td></tr>"
            for (md, ac, u, pr, rs, ts) in execs) if execs else
            "<tr><td colspan=6 class='empty'>No executions yet.</td></tr>")

        state = ("<span class='pill halt'>HALTED</span>" if halted
                 else "<span class='pill run'>● running</span>")
        kill = (
            f"<form class='inline' method='post' "
            f"action='/ui/control/{'resume' if halted else 'halt'}'>"
            f"<button class='{'app' if halted else 'halt'}'>"
            f"{'Resume' if halted else 'Halt all'}</button></form>")

        return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>pmct · copy-trade terminal</title><style>{_STYLE}</style>
<script>{_REFRESH_JS}</script></head><body><div id=app>
<header class=bar>
  <div class=brand>pmct<small>copy-trade terminal</small></div>
  {state} <span class='pill mode'>{_esc(mode).upper()}</span> {kill}
  <div class=stats>
    <div class=stat><b class=num>{len(accounts)}</b><span>tracked</span></div>
    <div class=stat><b class='num teal'>{len(pending)}</b><span>pending</span></div>
    <div class=stat><b class=num>{len(positions)}</b><span>open</span></div>
    <div class=stat><b>{_money(realized_total)}</b><span>realized</span></div>
  </div>
</header>
<main>
  <section class='panel hero'>
    <div class=phead><h2>Pending signals</h2>
      <span class=ct>{len(pending)}</span></div>
    <table><thead><tr><th>Market</th><th>Side</th><th class=r>Prob</th>
      <th>Source</th><th class=r>Stake</th><th class=r>Win / Risk</th>
      <th>Age</th><th class=r>Action</th>
      </tr></thead><tbody>{pending_body}</tbody></table>
  </section>
  <section class=panel>
    <div class=phead><h2>Tracked accounts</h2>
      <span class=ct>{len(accounts)}</span></div>
    <table><thead><tr><th>Account</th><th>Win rate</th><th class=r>ROI</th>
      <th class=r>Resolved</th><th class=r>Open</th><th class=r>Won/Settled</th>
      <th class=r>Realized</th></tr></thead><tbody>{acct_body}</tbody></table>
  </section>
  <div class=row2>
    <section class=panel>
      <div class=phead><h2>Open copies</h2>
        <span class=ct>{len(positions)}</span></div>
      <table><thead><tr><th>Market</th><th>Side</th><th>Source</th>
        <th class=r>Shares</th><th class=r>Cost</th><th class=r>Win / Risk</th>
        <th class=r>Entry</th></tr></thead><tbody>{pos_body}</tbody></table>
    </section>
    <section class=panel>
      <div class=phead><h2>Settled · outcomes</h2>
        <span class=ct>{len(settled)}</span></div>
      <table><thead><tr><th>Market</th><th>Side</th><th>Result</th>
        <th class=r>P&amp;L</th></tr></thead><tbody>{set_body}</tbody></table>
    </section>
  </div>
  <section class=panel>
    <div class=phead><h2>Executions</h2></div>
    <table><thead><tr><th>Mode</th><th>Action</th><th class=r>Size</th>
      <th class=r>Price</th><th>Result</th><th>Age</th></tr></thead>
      <tbody>{exec_body}</tbody></table>
  </section>
</main></div></body></html>"""

    @app.post("/ui/signals/{signal_id}/approve")
    async def ui_approve(signal_id: str, nonce: str, size: float | None = None):
        async with connect(db_path) as db:
            await repo.approve_signal(db, signal_id, nonce, size)
            await db.commit()
        return RedirectResponse("/", status_code=303)

    @app.post("/ui/signals/{signal_id}/reject")
    async def ui_reject(signal_id: str, nonce: str):
        async with connect(db_path) as db:
            await repo.reject_signal(db, signal_id, nonce)
            await db.commit()
        return RedirectResponse("/", status_code=303)

    @app.get("/control/status")
    async def control_status():
        async with connect(db_path) as db:
            halted = await repo.get_halted(db)
        return {"halted": halted}

    @app.post("/control/halt")
    async def control_halt():
        async with connect(db_path) as db:
            await repo.set_halted(db, True)
            await db.commit()
        return {"halted": True}

    @app.post("/control/resume")
    async def control_resume():
        async with connect(db_path) as db:
            await repo.set_halted(db, False)
            await db.commit()
        return {"halted": False}

    @app.post("/ui/control/halt")
    async def ui_halt():
        async with connect(db_path) as db:
            await repo.set_halted(db, True)
            await db.commit()
        return RedirectResponse("/", status_code=303)

    @app.post("/ui/control/resume")
    async def ui_resume():
        async with connect(db_path) as db:
            await repo.set_halted(db, False)
            await db.commit()
        return RedirectResponse("/", status_code=303)

    return app
