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

from . import calibration, store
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
            "tests": calibration.summary()["counts"],
            "llm_enabled": bool(os.environ.get("GEMINI_API_KEY"))}


# ----------------------------------------------------------------------------
# Scientific test loop (pre-registered hypothesis cards)
# ----------------------------------------------------------------------------
class TestReq(BaseModel):
    run_id: str
    niche_label: str
    theory: str
    hypothesis: str
    metric: str
    threshold: float
    deadline: str
    sample_metric: Optional[str] = None
    min_sample: Optional[float] = None
    p_user: Optional[float] = None
    ship_plan: Optional[str] = None
    est_hours: Optional[float] = None
    premortem: Optional[str] = None


class ResultReq(BaseModel):
    value: float
    notes: Optional[str] = None
    sample_reached: Optional[float] = None
    actual_hours: Optional[float] = None
    failure_cause: Optional[str] = None


class BlindScoreReq(BaseModel):
    niche_label: str
    score: int


class PowerReq(BaseModel):
    p_prior: float
    if_works_mrr: float = 0.0
    threshold: float
    min_sample: Optional[float] = None


class PositioningReq(BaseModel):
    run_id: str
    niche_label: str
    draft_text: str


class LaunchAuditReq(BaseModel):
    run_id: str
    niche_label: str
    app_name: str
    tagline: str = ""
    categories: list[str] = []
    pricing_mode: str = "free_beachhead"
    has_beachhead: Optional[bool] = None


class DeepDiveReq(BaseModel):
    run_id: str
    niche_label: str
    refresh: bool = False


class QueryAuditReq(BaseModel):
    platform: str
    query: str


class TractionReq(BaseModel):
    reached: bool


def _niche_from_run(run_id: str, label: str) -> tuple[dict, dict]:
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "unknown run")
    for n in run.get("ranked", []):
        if n["label"] == label:
            return run, n
    raise HTTPException(404, "niche not in this run's ranking")


def _platform_has_beachhead(platform: str) -> bool:
    return any(
        t.get("traction_reached") == 1 or t.get("traction_reached") is True
        for t in store.list_tests(platform)
    )


@app.get("/api/runs/{run_id}/blind")
async def get_blind(run_id: str):
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "unknown run")
    scores = store.get_blind_scores(run_id)
    return {"scores": scores, "blend": calibration.blattberg_hoch_blend(run.get("ranked", []), scores)}


@app.post("/api/runs/{run_id}/blind")
async def save_blind(run_id: str, req: BlindScoreReq):
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "unknown run")
    try:
        scores = store.set_blind_score(run_id, req.niche_label, req.score)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"scores": scores, "blend": calibration.blattberg_hoch_blend(run.get("ranked", []), scores)}


@app.get("/api/runs/{run_id}/suites")
async def get_suites(run_id: str):
    from . import portfolio
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "unknown run")
    return portfolio.build_suites(run, store.list_tests(run["platform"]))


@app.post("/api/tests/power")
async def test_power(req: PowerReq):
    return calibration.test_power_evsi(req.p_prior, req.if_works_mrr, req.threshold, req.min_sample)


@app.post("/api/positioning")
async def positioning(req: PositioningReq):
    from .pipeline import positioning_score
    _, n = _niche_from_run(req.run_id, req.niche_label)
    try:
        return positioning_score(n, req.draft_text)
    except ValueError as e:
        raise HTTPException(400, str(e))


class AllocatorApp(BaseModel):
    name: str
    niche_label: Optional[str] = None
    installs: float = 0.0
    reviews: int = 0
    sprints_spent: int = 1
    p_prior: float = 0.06
    if_works_mrr: float = 2500.0
    d7_activation_pct: Optional[float] = None


class AllocatorReq(BaseModel):
    platform: str = "atlassian"
    run_id: Optional[str] = None
    live_apps: Optional[list[AllocatorApp]] = None


def _default_live_apps_and_untested(platform: str, run_id: Optional[str] = None) -> tuple[list[dict], list[dict], bool]:
    runs = store.list_runs()
    run = store.get_run(run_id) if run_id else None
    if not run:
        match = next((r for r in runs if r["platform"] == platform), None)
        if not match and runs:
            match = runs[0]
            platform = match["platform"]
        run = store.get_run(match["run_id"]) if match else None
    ranked = (run or {}).get("ranked") or []
    mrr_by_lbl = {n["label"].lower(): float((n.get("ev") or {}).get("if_works_mrr_p50") or 2500.0) for n in ranked}

    tests = store.list_tests(platform)
    has_bh = any(t.get("traction_reached") == 1 or t.get("traction_reached") is True for t in tests)
    live = []
    for t in tests:
        if t.get("status") in ("open", "pass"):
            lbl = t.get("niche_label") or "Live Test"
            inst = float(t.get("result_value") or 0.0)
            live.append({
                "name": lbl,
                "niche_label": lbl,
                "installs": inst,
                "reviews": 0,
                "sprints_spent": 1,
                "p_prior": float(t.get("p_engine") or 0.06),
                "if_works_mrr": mrr_by_lbl.get(lbl.lower(), 2500.0),
                "d7_activation_pct": None,
            })
    return live, ranked, has_bh


@app.get("/api/allocator")
async def get_allocator(platform: str = "atlassian", run_id: Optional[str] = None):
    from . import allocator
    live, ranked, has_bh = _default_live_apps_and_untested(platform, run_id)
    return allocator.recommend_next_sprint(live, ranked, platform, has_beachhead=has_bh)


@app.post("/api/allocator")
async def post_allocator(req: AllocatorReq):
    from . import allocator
    live_default, ranked, has_bh = _default_live_apps_and_untested(req.platform, req.run_id)
    live = [a.model_dump() for a in req.live_apps] if req.live_apps is not None else live_default
    return allocator.recommend_next_sprint(live, ranked, req.platform, has_beachhead=has_bh)


@app.get("/api/launch-recs")
async def launch_recs(run_id: str, label: str):
    from . import launch_optimizer
    run, n = _niche_from_run(run_id, label)
    plat = run["platform"]
    dd = launch_optimizer.load_cached_deepdive(label, plat)
    return {
        "niche_label": label,
        "platform": plat,
        "has_beachhead": _platform_has_beachhead(plat),
        "categories": launch_optimizer.recommend_categories(n, plat),
        "moat_signals": launch_optimizer.strategic_moat_signals(n, plat),
        "blueprint": launch_optimizer.cold_start_blueprint(n, plat, dd),
    }


@app.post("/api/launch-audit")
async def launch_audit(req: LaunchAuditReq):
    from . import launch_optimizer
    run, n = _niche_from_run(req.run_id, req.niche_label)
    plat = run["platform"]
    bh = _platform_has_beachhead(plat) if req.has_beachhead is None else bool(req.has_beachhead)
    try:
        return launch_optimizer.audit_listing(
            n, plat,
            app_name=req.app_name,
            tagline=req.tagline,
            categories=req.categories,
            pricing_mode=req.pricing_mode,
            has_beachhead=bh,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/deepdive")
async def deepdive(req: DeepDiveReq):
    from . import buyer_intent
    run, n = _niche_from_run(req.run_id, req.niche_label)
    return await buyer_intent.deep_dive(n, run["platform"], refresh=req.refresh)


@app.post("/api/query-audit")
async def query_audit(req: QueryAuditReq):
    from . import buyer_intent
    try:
        return await buyer_intent.audit_query_standalone(req.query, req.platform)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/tests")
async def tests(platform: Optional[str] = None):
    return calibration.summary(platform)


@app.get("/api/tests/draft")
async def test_draft(run_id: str, label: str, theory: Optional[str] = None, hypothesis: Optional[str] = None):
    run, n = _niche_from_run(run_id, label)
    draft = {**calibration.default_card(run["platform"], n), "p_engine": n["ev"]["odds_p50"],
             "if_works_mrr": n["ev"].get("if_works_mrr_p50", 0.0),
             "platform": run["platform"], "niche_label": label}
    if theory and theory.strip():
        draft["theory"] = theory.strip()
    if hypothesis and hypothesis.strip():
        draft["hypothesis"] = hypothesis.strip()
    return draft


@app.post("/api/tests")
async def create_test(t: TestReq):
    run, n = _niche_from_run(t.run_id, t.niche_label)
    if not t.theory.strip() or not t.hypothesis.strip() or not t.metric.strip():
        raise HTTPException(400, "theory, hypothesis and metric are all required")
    tid = store.create_test({**t.model_dump(), "platform": run["platform"],
                             "p_engine": n["ev"]["odds_p50"], "niche_keywords": n.get("keywords") or []})
    return store.get_test(tid)


@app.post("/api/tests/{tid}/result")
async def test_result(tid: int, r: ResultReq):
    try:
        store.close_test(tid, r.value, r.notes, r.sample_reached, r.actual_hours, r.failure_cause)
    except KeyError:
        raise HTTPException(404, "unknown test")
    except ValueError as e:
        raise HTTPException(409, str(e))
    return next(t for t in calibration.summary()["tests"] if t["id"] == tid)


@app.post("/api/tests/{tid}/traction")
async def test_traction(tid: int, r: TractionReq):
    try:
        store.set_traction(tid, r.reached)
    except KeyError:
        raise HTTPException(404, "unknown test")
    except ValueError as e:
        raise HTTPException(409, str(e))
    return calibration.summary()


@app.get("/api/validation")
async def get_validation():
    from . import validate
    data = validate.load_saved()
    if data:
        data["forecasts"] = validate.test_forecasts()   # always fresh
    return data


@app.get("/api/forecasts")
async def get_forecasts(platform: Optional[str] = None):
    return store.list_forecasts(platform)


@app.get("/api/arbitrage")
async def get_arbitrage(
    target: str = "both",
    refresh: bool = False,
    include_contested: bool = False,
    show_mirages: bool = False,
    show_free_bundles: bool = False,
    min_hs_installs: int = 150,
):
    from .adapters import zoho_pipedrive
    from . import arbitrage
    hs, zo, pd, pd_kb = await asyncio.gather(
        zoho_pipedrive.load_hubspot_raw(refresh=refresh),
        zoho_pipedrive.fetch_zoho_crm(refresh=refresh),
        zoho_pipedrive.fetch_pipedrive(refresh=refresh),
        zoho_pipedrive.fetch_pipedrive_kb_articles(refresh=refresh),
    )
    min_i = max(1, int(min_hs_installs))
    native_slugs = [
        a["slug"] for a in hs
        if a.get("slug") and arbitrage.is_native_micro_tool(a, min_installs=min_i)[0]
    ]
    hs_pricing = await zoho_pipedrive.fetch_hubspot_pricing(native_slugs, refresh=refresh)
    return arbitrage.find_crm_arbitrage(
        hs, zo, pd,
        target_store=target,
        min_hs_installs=min_i,
        include_contested=include_contested,
        pd_kb_articles=pd_kb,
        show_mirages=show_mirages,
        hs_pricing=hs_pricing,
        show_free_bundles=show_free_bundles,
    )


@app.get("/api/arbitrage/verify")
async def get_arbitrage_verify(query: str, store: str = "zoho"):
    import re
    from .adapters import zoho_pipedrive
    q = (query or "").strip()
    if len(q) < 2:
        raise HTTPException(400, "query must be at least 2 characters")
    zoho_res, pd_kb = await asyncio.gather(
        zoho_pipedrive.search_zoho_kb_and_community(q),
        zoho_pipedrive.fetch_pipedrive_kb_articles(),
    )
    toks = [t for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) >= 3 and t not in {"for", "with", "crm", "zoho", "pipedrive", "hubspot", "workflow", "actions", "tool"}]
    pd_hits = []
    if toks:
        for a in pd_kb:
            sl = (a.get("slug") or "").lower()
            hits = sum(1 for t in toks if t in sl)
            if hits >= max(1, min(2, len(toks))):
                pd_hits.append((hits, a))
        pd_hits.sort(key=lambda x: -x[0])
    return {
        "query": q,
        "store": store,
        "zoho_kb": zoho_res.get("kb_articles") or [],
        "zoho_community": zoho_res.get("community_threads") or [],
        "pipedrive_kb": [a for _, a in pd_hits[:4]],
    }


@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")
