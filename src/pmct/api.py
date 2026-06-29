from fastapi import FastAPI, HTTPException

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

    return app
