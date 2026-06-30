from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from pmct.store.db import connect
from pmct.store import repo


def create_app(db_path: str) -> FastAPI:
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
            positions = await db.execute_fetchall(
                "SELECT market_id, side, source_address, shares, size_usdc, "
                "status FROM copied_positions WHERE status='open' "
                "ORDER BY opened_at DESC")
            execs = await db.execute_fetchall(
                "SELECT mode, action, size_usdc, price, result, ts "
                "FROM executions ORDER BY ts DESC LIMIT 50")
        def _actions(s):
            n = s.get("nonce")
            if not n:
                return "<td>(awaiting notify)</td>"
            sid = s["id"]
            return (
                f"<td>"
                f"<form method='post' action='/ui/signals/{sid}/approve?nonce={n}' "
                f"style='display:inline'><button>Approve</button></form> "
                f"<form method='post' action='/ui/signals/{sid}/reject?nonce={n}' "
                f"style='display:inline'><button>Reject</button></form>"
                f"</td>"
            )

        rows = "".join(
            f"<tr><td>{s['id']}</td><td>{s['type']}</td><td>{s['side']}</td>"
            f"<td>{s['market_id']}</td><td>${s.get('proposed_size_usdc')}</td>"
            f"<td>consensus={s['consensus_n']}</td>{_actions(s)}</tr>"
            for s in pending
        )
        pos_rows = "".join(
            f"<tr><td>{m}</td><td>{sd}</td><td>{src}</td><td>{sh}</td>"
            f"<td>${u}</td><td>{st}</td></tr>"
            for (m, sd, src, sh, u, st) in positions
        )
        exec_rows = "".join(
            f"<tr><td>{mode}</td><td>{act}</td><td>${u}</td><td>{pr}</td>"
            f"<td>{res}</td><td>{ts}</td></tr>"
            for (mode, act, u, pr, res, ts) in execs
        )
        acct_rows = "".join(
            f"<tr><td>{a['address']}</td><td>{a['rank']}</td>"
            f"<td>{a['resolved_win_rate']}</td><td>{a['roi']}</td>"
            f"<td>{a['n_resolved']}</td><td>{a['n_open']}</td>"
            f"<td>{a['n_settled']}</td><td>{a['settled_wins']}</td>"
            f"<td>${a['realized_pnl']}</td></tr>"
            for a in accounts
        )
        settled_rows = "".join(
            f"<tr><td>{c['market_id']}</td><td>{c['side']}</td>"
            f"<td>{c['source_address']}</td>"
            f"<td>{'WON' if c['won'] else 'lost'}</td>"
            f"<td>${c['realized_pnl']}</td></tr>"
            for c in settled
        )
        banner = "HALTED" if halted else "running"
        return (
            f"<html><body><h1>pmct dashboard ({banner})</h1>"
            f"<h2>Tracked accounts</h2><table border=1>"
            f"<tr><th>account</th><th>rank</th><th>win%</th><th>roi</th>"
            f"<th>n_resolved</th><th>open</th><th>settled</th><th>wins</th>"
            f"<th>realized$</th></tr>{acct_rows}</table>"
            f"<h2>Pending signals</h2><table border=1>{rows}</table>"
            f"<h2>Open copied positions</h2><table border=1>{pos_rows}</table>"
            f"<h2>Settled copies (outcomes)</h2><table border=1>{settled_rows}</table>"
            f"<h2>Executions</h2><table border=1>{exec_rows}</table>"
            "</body></html>"
        )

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

    return app
