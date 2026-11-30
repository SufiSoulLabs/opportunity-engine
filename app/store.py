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
"""


@contextmanager
def conn():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.executescript(SCHEMA)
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
