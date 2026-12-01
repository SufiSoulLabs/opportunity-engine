"""SQLite persistence: listing snapshots (the compounding dataset), runs, and outcomes
(the ground truth for calibration)."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager

from .models import Listing

DB_PATH = os.environ.get("OE_DB", os.path.join(os.path.dirname(__file__), "..", "data", "engine.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
  platform TEXT, listing_id TEXT, ts REAL, demand REAL, rating REAL, num_ratings INTEGER,
  extra TEXT, PRIMARY KEY (platform, listing_id, ts));
CREATE INDEX IF NOT EXISTS snap_lookup ON snapshots(platform, listing_id, ts);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, ts REAL, url TEXT, platform TEXT, label TEXT, n_listings INTEGER, result TEXT);
CREATE TABLE IF NOT EXISTS outcomes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, run_id TEXT, niche_label TEXT,
  predicted_rank INTEGER, predicted_mrr_p50 REAL, verdict TEXT, observed_value REAL, notes TEXT);
CREATE TABLE IF NOT EXISTS actor_meta (
  id TEXT PRIMARY KEY, created_at TEXT, modified_at TEXT, fetched_ts REAL);
CREATE TABLE IF NOT EXISTS frame_snapshots (
  platform TEXT, ts REAL, n INTEGER, data BLOB, PRIMARY KEY (platform, ts));
CREATE TABLE IF NOT EXISTS tests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_ts REAL, run_id TEXT, platform TEXT,
  niche_label TEXT, niche_keywords TEXT, p_engine REAL, theory TEXT, hypothesis TEXT,
  metric TEXT, threshold REAL, deadline TEXT, card_hash TEXT,
  status TEXT DEFAULT 'open', result_value REAL, result_notes TEXT, closed_ts REAL,
  traction INTEGER, traction_ts REAL);
CREATE TABLE IF NOT EXISTS forecasts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_ts REAL, run_id TEXT, platform TEXT,
  url TEXT, due_6m TEXT, due_12m TEXT, picks TEXT, forecast_hash TEXT);
"""


_TEST_MIGRATIONS = (
    ("sample_metric", "TEXT"),
    ("min_sample", "REAL"),
    ("p_user", "REAL"),
    ("sample_reached", "REAL"),
    ("ship_plan", "TEXT"),
    ("est_hours", "REAL"),
    ("actual_hours", "REAL"),
    ("premortem", "TEXT"),
    ("failure_cause", "TEXT"),
)


@contextmanager
def conn():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.executescript(SCHEMA)
    existing = {r[1] for r in c.execute("PRAGMA table_info(tests)").fetchall()}
    for col, typ in _TEST_MIGRATIONS:
        if col not in existing:
            c.execute(f"ALTER TABLE tests ADD COLUMN {col} {typ}")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def save_snapshot(listings: list[Listing]) -> None:
    ts = time.time()
    rows = [(l.platform, l.id, ts, l.demand, l.rating, l.num_ratings,
             json.dumps({k: l.extra.get(k) for k in ("users7", "users30", "users90", "support_threads",
                                                       "support_threads_resolved") if k in l.extra}))
            for l in listings]
    with conn() as c:
        c.executemany("INSERT OR IGNORE INTO snapshots VALUES (?,?,?,?,?,?,?)", rows)


def prior_demand(platform: str, ids: list[str], min_age_days: float = 7) -> dict[str, tuple[float, float]]:
    """Most recent snapshot at least `min_age_days` old: id -> (demand, age_days)."""
    cutoff = time.time() - min_age_days * 86400
    out: dict[str, tuple[float, float]] = {}
    with conn() as c:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = (f"SELECT listing_id, demand, MAX(ts) FROM snapshots WHERE platform=? AND ts<=? "
                 f"AND listing_id IN ({','.join('?' * len(chunk))}) GROUP BY listing_id")
            for lid, d, ts in c.execute(q, [platform, cutoff, *chunk]):
                out[lid] = (d, (time.time() - ts) / 86400)
    return out


def save_run(run_id: str, url: str, platform: str, label: str, n: int, result: dict) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?)",
                  (run_id, time.time(), url, platform, label, n, json.dumps(result)))


def list_runs(limit: int = 20) -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT run_id, ts, url, platform, label, n_listings FROM runs ORDER BY ts DESC LIMIT ?",
                         (limit,)).fetchall()
    return [dict(zip(("run_id", "ts", "url", "platform", "label", "n_listings"), r)) for r in rows]


def get_run(run_id: str) -> dict | None:
    with conn() as c:
        row = c.execute("SELECT result FROM runs WHERE run_id=?", (run_id,)).fetchone()
    return json.loads(row[0]) if row else None


def log_outcome(o: dict) -> int:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO outcomes (ts, run_id, niche_label, predicted_rank, predicted_mrr_p50, verdict, "
            "observed_value, notes) VALUES (?,?,?,?,?,?,?,?)",
            (time.time(), o.get("run_id"), o.get("niche_label"), o.get("predicted_rank"),
             o.get("predicted_mrr_p50"), o.get("verdict"), o.get("observed_value"), o.get("notes")))
        return cur.lastrowid


def outcome_summary() -> dict:
    with conn() as c:
        rows = c.execute("SELECT verdict, COUNT(*) FROM outcomes GROUP BY verdict").fetchall()
    return {v: n for v, n in rows}


def get_actor_meta(ids: list[str], ttl_days: float) -> dict[str, tuple[str | None, str | None]]:
    cutoff = time.time() - ttl_days * 86400
    out: dict[str, tuple[str | None, str | None]] = {}
    with conn() as c:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = f"SELECT id, created_at, modified_at FROM actor_meta WHERE fetched_ts>=? AND id IN ({','.join('?' * len(chunk))})"
            for aid, cr, mo in c.execute(q, [cutoff, *chunk]):
                out[aid] = (cr, mo)
    return out


def put_actor_meta(rows: dict[str, tuple[str | None, str | None]]) -> None:
    ts = time.time()
    with conn() as c:
        c.executemany("INSERT OR REPLACE INTO actor_meta VALUES (?,?,?,?)",
                      [(k, v[0], v[1], ts) for k, v in rows.items()])


# ----------------------------------------------------------------------------
# Monthly frame snapshots: measure regime changes instead of assuming them
# ----------------------------------------------------------------------------
FRAME_SNAPSHOT_EVERY_DAYS = 28


def save_frame_snapshot(platform: str, rows: list[tuple[str, float, int]]) -> bool:
    """rows = (listing id, demand, crowded 0/1). Stored at most every ~4 weeks, gzipped."""
    import gzip
    now = time.time()
    with conn() as c:
        last = c.execute("SELECT MAX(ts) FROM frame_snapshots WHERE platform=?", (platform,)).fetchone()[0]
        if last and now - last < FRAME_SNAPSHOT_EVERY_DAYS * 86400:
            return False
        blob = gzip.compress(json.dumps(rows, separators=(",", ":")).encode())
        c.execute("INSERT INTO frame_snapshots VALUES (?,?,?,?)", (platform, now, len(rows), blob))
    return True


def regime_tracking(platform: str, since_iso: str, traction: float, min_days: int = 180) -> dict:
    """Actors that first appeared after the first post-change snapshot, and how many of them
    reached traction since. Crowded vs. non-crowded areas are split, so the post-change
    newcomer rate can be measured directly once enough time has passed."""
    import gzip
    from datetime import datetime
    since = datetime.fromisoformat(since_iso).timestamp()
    with conn() as c:
        snaps = c.execute("SELECT ts, data FROM frame_snapshots WHERE platform=? AND ts>=? ORDER BY ts",
                          (platform, since)).fetchall()
    if not snaps:
        return {"status": "not started", "snapshots": 0}
    first_ts = snaps[0][0]
    out = {"status": "tracking", "snapshots": len(snaps), "since": since_iso,
           "baseline_date": time.strftime("%Y-%m-%d", time.gmtime(first_ts)),
           "days_tracked": round((time.time() - first_ts) / 86400), "min_days": min_days}
    if len(snaps) < 2:
        out["note"] = "baseline saved; new entrants become visible from the next monthly snapshot"
        return out
    base_ids = {r[0] for r in json.loads(gzip.decompress(snaps[0][1]))}
    latest = json.loads(gzip.decompress(snaps[-1][1]))
    new = [r for r in latest if r[0] not in base_ids]
    for key, sel in (("crowded", 1), ("other", 0)):
        grp = [r for r in new if r[2] == sel]
        out[key] = {"entrants": len(grp), "reached_traction": sum(1 for r in grp if r[1] >= traction)}
    if out["days_tracked"] < min_days:
        out["note"] = f"too early to read: entrants need ~{min_days} days to show traction"
    return out


# ----------------------------------------------------------------------------
# Scientific test loop: pre-registered hypothesis cards
# ----------------------------------------------------------------------------
TEST_COLS = ("id", "created_ts", "run_id", "platform", "niche_label", "niche_keywords", "p_engine",
             "theory", "hypothesis", "metric", "threshold", "deadline", "card_hash", "status",
             "result_value", "result_notes", "closed_ts", "traction", "traction_ts",
             "sample_metric", "min_sample", "p_user", "sample_reached",
             "ship_plan", "est_hours", "actual_hours", "premortem", "failure_cause")
_LOCKED = ("niche_label", "p_engine", "theory", "hypothesis", "metric", "threshold", "deadline")
_LOCKED_V51 = ("sample_metric", "min_sample", "p_user")
_LOCKED_V52 = ("ship_plan", "est_hours")
_LOCKED_V56 = ("premortem",)


def card_hash(t: dict) -> str:
    import hashlib
    d = {k: t.get(k) for k in _LOCKED + ("created_ts",)}
    if any(t.get(k) is not None for k in _LOCKED_V51):
        for k in _LOCKED_V51:
            d[k] = t.get(k)
    if any(t.get(k) is not None for k in _LOCKED_V52):
        for k in _LOCKED_V52:
            d[k] = t.get(k)
    if any(t.get(k) is not None for k in _LOCKED_V56):
        for k in _LOCKED_V56:
            d[k] = t.get(k)
    for k in ("p_engine", "threshold", "created_ts", "min_sample", "p_user", "est_hours"):
        if k in d and d[k] is not None:
            d[k] = float(d[k])
    payload = json.dumps(d, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def create_test(t: dict) -> int:
    t = dict(t, created_ts=time.time())
    t["card_hash"] = card_hash(t)
    with conn() as c:
        cur = c.execute(
            "INSERT INTO tests (created_ts, run_id, platform, niche_label, niche_keywords, p_engine, theory, "
            "hypothesis, metric, threshold, deadline, card_hash, sample_metric, min_sample, p_user, ship_plan, "
            "est_hours, premortem) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t["created_ts"], t.get("run_id"), t["platform"], t["niche_label"],
             json.dumps(t.get("niche_keywords") or []), t["p_engine"], t["theory"], t["hypothesis"],
             t["metric"], t["threshold"], t["deadline"], t["card_hash"],
             t.get("sample_metric"), t.get("min_sample"), t.get("p_user"),
             t.get("ship_plan"), t.get("est_hours"), t.get("premortem")))
        return cur.lastrowid


def _row(r) -> dict:
    d = dict(zip(TEST_COLS, r))
    d["niche_keywords"] = json.loads(d["niche_keywords"] or "[]")
    d["intact"] = card_hash(d) == d["card_hash"]     # pre-registration untouched?
    return d


def list_tests(platform: str | None = None) -> list[dict]:
    q = f"SELECT {','.join(TEST_COLS)} FROM tests" + (" WHERE platform=?" if platform else "") + " ORDER BY created_ts DESC"
    with conn() as c:
        return [_row(r) for r in c.execute(q, (platform,) if platform else ())]


def get_test(tid: int) -> dict | None:
    with conn() as c:
        r = c.execute(f"SELECT {','.join(TEST_COLS)} FROM tests WHERE id=?", (tid,)).fetchone()
    return _row(r) if r else None


def close_test(tid: int, value: float, notes: str | None,
               sample_reached: float | None = None, actual_hours: float | None = None,
               failure_cause: str | None = None) -> dict:
    """Verdict comes from the PRE-REGISTERED threshold & minimum sample, not from the operator.

    Phase 5.3: If a minimum qualified sample was locked and not reached, verdict is 'inconclusive'
    so underpowered distribution does not falsely falsify the niche.
    """
    t = get_test(tid)
    if not t:
        raise KeyError("unknown test")
    if t["status"] != "open":
        raise ValueError("test already closed; results can't be rewritten")
    if t.get("min_sample") is not None and sample_reached is not None and sample_reached < t["min_sample"]:
        status = "inconclusive"
    else:
        status = "pass" if value >= t["threshold"] else "kill"
    cause = failure_cause.strip().lower() if (failure_cause and failure_cause.strip()) else None
    if cause and cause not in ("market", "wedge", "distribution", "execution", "chance"):
        cause = None
    with conn() as c:
        c.execute(
            "UPDATE tests SET status=?, result_value=?, result_notes=?, sample_reached=?, actual_hours=?, "
            "failure_cause=?, closed_ts=? WHERE id=?",
            (status, value, notes, sample_reached, actual_hours, cause, time.time(), tid))
    return get_test(tid)


def get_blind_scores(run_id: str) -> dict[str, int]:
    """Load persisted independent (blind) 1-5 human scores for a run (Blattberg & Hoch 1990)."""
    raw = get_actor_meta([f"blind:{run_id}"], ttl_days=3650).get(f"blind:{run_id}")
    if not raw or not raw[0]:
        return {}
    try:
        data = json.loads(raw[0])
        return {str(k): int(v) for k, v in data.items() if 1 <= int(v) <= 5}
    except Exception:
        return {}


def set_blind_score(run_id: str, label: str, score: int) -> dict[str, int]:
    if not (1 <= int(score) <= 5):
        raise ValueError("score must be 1..5")
    cur = get_blind_scores(run_id)
    cur[str(label)] = int(score)
    put_actor_meta({f"blind:{run_id}": (json.dumps(cur), None)})
    return cur


def set_traction(tid: int, reached: bool) -> dict:
    t = get_test(tid)
    if not t:
        raise KeyError("unknown test")
    if t["status"] == "open":
        raise ValueError("close the 14-day test first")
    with conn() as c:
        c.execute("UPDATE tests SET traction=?, traction_ts=? WHERE id=?", (int(reached), time.time(), tid))
    return get_test(tid)


# ----------------------------------------------------------------------------
# T6: Forward forecast ledger (freeze today's picks, hash-locked, scored at 6 & 12 months)
# ----------------------------------------------------------------------------
def forecast_hash(d: dict) -> str:
    import hashlib
    payload = json.dumps({
        "created_ts": float(d["created_ts"]), "run_id": d["run_id"], "platform": d["platform"],
        "url": d["url"], "due_6m": d["due_6m"], "due_12m": d["due_12m"], "picks": d["picks"],
    }, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def save_forecast(run_id: str, platform: str, url: str, ranked: list[dict],
                  min_gap_days: float = 28) -> bool:
    """Freeze today's ranked picks for future scoring (at most once per month per scope)."""
    if not ranked:
        return False
    now = time.time()
    with conn() as c:
        last = c.execute("SELECT MAX(created_ts) FROM forecasts WHERE platform=? AND url=?",
                         (platform, url)).fetchone()[0]
        if last and now - last < min_gap_days * 86400:
            return False
        picks = [{"label": n["label"], "rank": n["ev"].get("rank"),
                  "test_next_rank": n["ev"].get("test_next_rank"),
                  "odds_p50": round(float(n["ev"].get("odds_p50") or 0), 5),
                  "mrr_p25": round(float(n["ev"].get("mrr_p25") or 0), 2),
                  "if_works_mrr_p50": round(float(n["ev"].get("if_works_mrr_p50") or 0), 2),
                  "keywords": n.get("keywords") or []} for n in ranked[:20]]
        due_6m = time.strftime("%Y-%m-%d", time.gmtime(now + 180 * 86400))
        due_12m = time.strftime("%Y-%m-%d", time.gmtime(now + 365 * 86400))
        rec = {"created_ts": now, "run_id": run_id, "platform": platform, "url": url,
               "due_6m": due_6m, "due_12m": due_12m, "picks": picks}
        h = forecast_hash(rec)
        c.execute("INSERT INTO forecasts (created_ts, run_id, platform, url, due_6m, due_12m, picks, forecast_hash) "
                  "VALUES (?,?,?,?,?,?,?,?)",
                  (now, run_id, platform, url, due_6m, due_12m, json.dumps(picks), h))
    return True


def list_forecasts(platform: str | None = None) -> list[dict]:
    cols = ("id", "created_ts", "run_id", "platform", "url", "due_6m", "due_12m", "picks", "forecast_hash")
    q = f"SELECT {','.join(cols)} FROM forecasts" + (" WHERE platform=?" if platform else "") + " ORDER BY created_ts DESC"
    today = time.strftime("%Y-%m-%d", time.gmtime())
    out = []
    with conn() as c:
        for r in c.execute(q, (platform,) if platform else ()):
            d = dict(zip(cols, r))
            d["picks"] = json.loads(d["picks"] or "[]")
            d["intact"] = forecast_hash(d) == d["forecast_hash"]
            d["created_date"] = time.strftime("%Y-%m-%d", time.gmtime(d["created_ts"]))
            if today >= d["due_12m"]:
                d["status"] = "ready_12m"
            elif today >= d["due_6m"]:
                d["status"] = "ready_6m"
            else:
                d["status"] = "maturing"
            out.append(d)
    return out
