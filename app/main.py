"""FastAPI server: background analysis jobs + static UI."""
from __future__ import annotations

import asyncio
import os
import time
import traceback
import uuid
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import store
from .pipeline import run
from .router import SUPPORTED, UnsupportedURL

app = FastAPI(title="Opportunity Engine")
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")
JOBS: dict[str, dict] = {}


class AnalyzeReq(BaseModel):
    url: str
    focus: Optional[str] = None
    max_listings: Optional[int] = None


class OutcomeReq(BaseModel):
    run_id: str
    niche_label: str
    predicted_rank: Optional[int] = None
    predicted_mrr_p50: Optional[float] = None
    verdict: str  # "pass" | "kill"
    observed_value: Optional[float] = None
    notes: Optional[str] = None


@app.post("/api/analyze")
async def analyze(req: AnalyzeReq):
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "status": "running", "log": [], "result": None, "error": None, "started": time.time()}
    JOBS[jid] = job

    def progress(msg: str):
        job["log"].append({"t": round(time.time() - job["started"], 1), "msg": msg})

    async def go():
        try:
            job["result"] = await run(req.url, req.focus, req.max_listings, progress)
            job["status"] = "done"
        except UnsupportedURL as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:  # surface, don't hide
            traceback.print_exc()
            job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"

    asyncio.create_task(go())
    return {"job_id": jid}


@app.get("/api/jobs/{jid}")
async def job(jid: str):
    if jid not in JOBS:
        raise HTTPException(404, "unknown job")
    return JOBS[jid]


@app.get("/api/runs")
async def runs():
    return store.list_runs()


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str):
    r = store.get_run(run_id)
    if not r:
        raise HTTPException(404, "unknown run")
    return r


@app.post("/api/outcomes")
async def outcome(o: OutcomeReq):
    if o.verdict not in ("pass", "kill"):
        raise HTTPException(400, "verdict must be 'pass' or 'kill'")
    return {"id": store.log_outcome(o.model_dump()), "summary": store.outcome_summary()}


@app.get("/api/meta")
async def meta():
    return {"supported": SUPPORTED, "outcomes": store.outcome_summary(),
            "llm_enabled": bool(os.environ.get("GEMINI_API_KEY"))}


@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")
