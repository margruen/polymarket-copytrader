from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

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
            positions = await db.execute_fetchall(
                "SELECT market_id, side, source_address, shares, size_usdc, "
                "status FROM copied_positions ORDER BY opened_at DESC")
            execs = await db.execute_fetchall(
                "SELECT mode, action, size_usdc, price, result, ts "
                "FROM executions ORDER BY ts DESC LIMIT 50")
        rows = "".join(
            f"<tr><td>{s['id']}</td><td>{s['type']}</td><td>{s['side']}</td>"
            f"<td>{s['market_id']}</td><td>${s.get('proposed_size_usdc')}</td>"
            f"<td>consensus={s['consensus_n']}</td></tr>"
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
        banner = "HALTED" if halted else "running"
        return (
            f"<html><body><h1>pmct dashboard ({banner})</h1>"
            f"<h2>Pending signals</h2><table border=1>{rows}</table>"
            f"<h2>Copied positions</h2><table border=1>{pos_rows}</table>"
            f"<h2>Executions</h2><table border=1>{exec_rows}</table>"
            "</body></html>"
        )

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
