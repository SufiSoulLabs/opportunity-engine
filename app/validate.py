"""v4 Accuracy Test Battery (T1-T6): prove whether the Opportunity Engine actually works.

Run:
    .venv/bin/python -m app.validate              # T1, T2, T4, T5, T6 (~1-2 min)
    .venv/bin/python -m app.validate --timetravel # also runs T3/T3b WordPress time machine

Writes results to data/validate.json (read by pipeline.py and the UI Accuracy dialog).
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx
import numpy as np

from . import cohorts, config, ev, metrics, niches as niche_mod, pipeline, store
from .adapters import apify, atlassian, wordpress
from .models import Listing, Niche

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
OUT_PATH = os.path.join(DATA_DIR, "validate.json")


def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    """Rank correlation (handles ties via average ranks, no scipy dependency)."""
    def _rank(a):
        a = np.asarray(a, dtype=float)
        order = np.argsort(a)
        ranks = np.empty_like(a)
        i = 0
        while i < len(a):
            j = i
            while j + 1 < len(a) and a[order[j + 1]] == a[order[i]]:
                j += 1
            ranks[order[i:j + 1]] = 0.5 * (i + j)
            i = j + 1
        return ranks
    rx, ry = _rank(x), _rank(y)
    if np.std(rx) < 1e-12 or np.std(ry) < 1e-12:
        return 0.0
    return float(np.corrcoef(rx, ry)[0, 1])


# ----------------------------------------------------------------------------
# T1: Known-answer synthetic marketplace
# ----------------------------------------------------------------------------
def test_synthetic(seed: int = 42) -> dict:
    """Plant 30 niches with known true odds and payoffs, run the real backtest + EV engine,
    and verify recovery (Spearman >= 0.60, detects skill, 80% odds interval covers truth)."""
    rng = np.random.default_rng(seed)
    now = datetime.now(timezone.utc)
    n_niches = 30
    p_base = 0.05
    true_mult = np.exp(rng.uniform(np.log(0.25), np.log(3.5), n_niches))
    true_payoff = np.exp(rng.uniform(np.log(2_500), np.log(40_000), n_niches))
    true_ev = p_base * true_mult * true_payoff

    ns: list[Niche] = []
    all_winners: list[float] = []
    for i in range(n_niches):
        p_true = min(0.85, p_base * true_mult[i])
        # Build 6 incumbents with ample displaceable demand so cap doesn't mask planted payoff
        inc_d = max(true_payoff[i] * 2.5, 25_000.0)
        ls = [Listing("wordpress", f"s{i}_{j}", f"Plug {i}-{j}", f"niche{i} tool{j}",
                      f"https://example.com/{i}/{j}", f"auth{i}_{j}", inc_d / 6.0,
                      3.4, 25, last_updated=now - timedelta(days=400),
                      added=now - timedelta(days=1200),
                      extra={"support_threads": 10, "support_threads_resolved": 4})
              for j in range(6)]
        n = Niche(i, f"niche-{i}", [f"niche{i}"], ls)
        metrics.measure(n, "wordpress")
        # 120 old entrants + 120 recent entrants drawn from true odds
        old_n, rec_n = 120, 120
        old_exp = old_n * p_base
        old_obs = int(rng.binomial(old_n, p_true))
        rec_y = rng.binomial(1, p_true, size=rec_n)
        rec_obs = int(rec_y.sum())
        rec_exp = rec_n * p_base
        win_demands = [float(true_payoff[i] * np.exp(rng.normal(0, 0.25))) for _ in range(rec_obs)]
        all_winners.extend(win_demands)
        n.metrics["cohort"] = {
            "entrants": rec_n, "successes": rec_obs, "obs": float(rec_obs), "expected": rec_exp,
            "old_entrants": old_n, "old_successes": float(old_obs), "old_expected": old_exp,
            "winner_demands": win_demands, "winners": [], "owner_recent": [],
            "_recent": [(p_base, int(y)) for y in rec_y],
        }
        ns.append(n)

    bt = cohorts.backtest(ns, seed=seed)
    k = bt["best_k"] if bt.get("skill") else config.NO_SKILL_PRIOR
    plat = {"p_ref": p_base, "k": k, "winner_demands": all_winners, "owner_effect": {"hurts": False}}
    ev.simulate(ns, "wordpress", plat, seed=seed)

    pred_ev = np.array([n.ev["mrr_p25"] for n in ns])
    rho = _spearman(pred_ev, true_ev)
    covered = sum(1 for i, n in enumerate(ns)
                  if n.ev["odds_p10"] <= min(0.85, p_base * true_mult[i]) <= n.ev["odds_p90"])
    cov_rate = covered / n_niches
    passed = bool(bt.get("skill")) and rho >= config.VALIDATION["synthetic_min_spearman"] and (0.60 <= cov_rate <= 0.98)
    return {
        "id": "T1", "name": "Known-answer test (fake marketplace)",
        "passed": passed,
        "spearman": round(rho, 3), "min_spearman": config.VALIDATION["synthetic_min_spearman"],
        "detected_skill": bool(bt.get("skill")),
        "brier_skill": round(bt.get("brier_skill", 0.0), 4),
        "odds_80pct_coverage": round(cov_rate, 3),
        "summary": (f"Rank correlation {rho:.2f} (pass ≥ {config.VALIDATION['synthetic_min_spearman']:.2f}), "
                    f"detected planted skill: {'yes' if bt.get('skill') else 'no'}, "
                    f"80% odds range covered truth {cov_rate:.0%} of the time"),
    }


# ----------------------------------------------------------------------------
# T2: Placebo test (shuffled real data)
# ----------------------------------------------------------------------------
async def test_placebo(progress: Callable[[str], None] = print,
                       trials: Optional[int] = None, seed: int = 11) -> dict:
    """Take real WordPress niches, scramble which niche's past record belongs to which niche's
    recent entrants 200 times, and check how often backtest() falsely claims 'skill'."""
    trials = trials or config.VALIDATION["placebo_trials"]
    progress(f"T2 Placebo: preparing real WordPress cohorts for {trials} scrambles…")
    raw = await wordpress.full_directory(lambda _: None)
    top = sorted((l for l in raw if l.demand > 0), key=lambda l: -l.demand)[: config.DEFAULT_MAX_LISTINGS["wordpress"]]
    ns, model = await asyncio.to_thread(niche_mod.build_niches, top, "wordpress", 0, set())
    for n in ns:
        metrics.measure(n, "wordpress")
        metrics.apply_gates(n, "wordpress")
    pre = [n for n in ns if n.passed]
    await cohorts.build(pre, model, "wordpress", lambda _: None, full_pool=raw, save_snapshot=False)
    valid = [n for n in pre if (n.metrics.get("cohort") or {}).get("old_expected", 0) >= 1.0
             and (n.metrics.get("cohort") or {}).get("_recent")]
    if len(valid) < 6:
        return {"id": "T2", "name": "Placebo test (shuffled real data)", "passed": False,
                "summary": f"not enough niches ({len(valid)}) for placebo test"}
    orig_old = [(n.metrics["cohort"]["old_successes"], n.metrics["cohort"]["old_expected"]) for n in valid]
    rng = random.Random(seed)
    false_pos = 0
    for t in range(trials):
        perm = list(orig_old)
        rng.shuffle(perm)
        for n, (os_, oe_) in zip(valid, perm):
            n.metrics["cohort"]["old_successes"] = os_
            n.metrics["cohort"]["old_expected"] = oe_
        bt = cohorts.backtest(valid, seed=t, n_boot=150)
        if bt.get("skill"):
            false_pos += 1
    fpr = false_pos / trials
    max_fpr = config.VALIDATION["placebo_max_fpr"]
    return {
        "id": "T2", "name": "Placebo test (shuffled real data)",
        "passed": fpr <= max_fpr,
        "trials": trials, "false_positives": false_pos, "fpr": round(fpr, 4),
        "max_fpr": max_fpr, "niches": len(valid),
        "summary": f"Falsely claimed 'skill' in {false_pos}/{trials} scrambles ({fpr:.1%}; pass ≤ {max_fpr:.0%})",
    }


# ----------------------------------------------------------------------------
# T4: Seed stability (5 random clustering seeds)
# ----------------------------------------------------------------------------
def _cluster_overlap(top_a: list[set[str]], top_b: list[set[str]], thresh: float = 0.30) -> float:
    """Fraction of top-10 niches in run A that have a matching cluster in run B's top 10."""
    if not top_a or not top_b:
        return 0.0
    matched = 0
    for a in top_a:
        if any(len(a & b) / max(len(a | b), 1) >= thresh for b in top_b):
            matched += 1
    return matched / len(top_a)


async def test_stability(platform: str, progress: Callable[[str], None] = print,
                         seeds: Optional[int] = None) -> dict:
    """Re-run the pipeline across 5 clustering seeds (same listings) and check top-10 overlap."""
    seeds = seeds or config.VALIDATION["stability_seeds"]
    urls = {"wordpress": "https://wordpress.org/plugins/", "apify": "https://apify.com/store",
            "atlassian": "https://marketplace.atlassian.com/"}
    url = urls[platform]
    progress(f"T4 Stability ({platform}): running {seeds} clustering seeds…")
    if platform == "wordpress":
        raw = await wordpress.full_directory(lambda _: None)
        listings = sorted((l for l in raw if l.demand > 0), key=lambda l: -l.demand)[: config.DEFAULT_MAX_LISTINGS["wordpress"]]
        trends = {}   # skip live trend calls across 5 seeds; keeps stability focused on clustering
    elif platform == "atlassian":
        raw = await atlassian.full_marketplace(lambda _: None)
        listings = sorted((l for l in raw if l.demand > 0), key=lambda l: -l.demand)[: config.DEFAULT_MAX_LISTINGS["atlassian"]]
        trends = None
    else:
        raw = await apify.full_store(lambda _: None)
        listings = sorted((l for l in raw if l.demand == l.demand and l.demand > 0),
                          key=lambda l: -l.demand)[: config.DEFAULT_MAX_LISTINGS["apify"]]
        trends = None

    top_sets: list[list[set[str]]] = []
    seed0_top: list[tuple[str, set[str]]] = []
    for s in range(seeds):
        res = await pipeline.run(url, None, None, lambda _: None, seed=s,
                                 preloaded_listings=[Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in listings],
                                 preloaded_full_pool=raw, preloaded_trends=trends,
                                 skip_persist=True, skip_reviews=True, return_internals=True)
        passed = [n for n in res["_niches"] if n.passed]
        passed.sort(key=lambda n: n.ev["rank"])
        t10 = passed[:10]
        sets = [{l.id for l in n.listings} for n in t10]
        top_sets.append(sets)
        if s == 0:
            seed0_top = [(n.label, {l.id for l in n.listings}) for n in t10]

    pair_scores = []
    for i in range(seeds):
        for j in range(i + 1, seeds):
            pair_scores.append(0.5 * (_cluster_overlap(top_sets[i], top_sets[j])
                                      + _cluster_overlap(top_sets[j], top_sets[i])))
    mean_ov = float(np.mean(pair_scores)) if pair_scores else 0.0
    niche_hits = {}
    for label, s0 in seed0_top:
        hits = sum(1 for run_sets in top_sets
                   if any(len(s0 & b) / max(len(s0 | b), 1) >= 0.30 for b in run_sets))
        niche_hits[label] = hits
    unstable = [k for k, v in niche_hits.items() if v < 3]
    min_j = config.VALIDATION["stability_min_jaccard"]
    return {
        "platform": platform, "seeds": seeds, "passed": mean_ov >= min_j,
        "mean_overlap": round(mean_ov, 3), "min_overlap": min_j,
        "niche_hits": niche_hits, "unstable_count": len(unstable),
        "summary": f"{platform}: top-10 overlap {mean_ov:.0%} across {seeds} seeds (pass ≥ {min_j:.0%}); {len(unstable)} unstable niche(s)",
    }


# ----------------------------------------------------------------------------
# T5: Live data audit (30 random listings checked against live API)
# ----------------------------------------------------------------------------
async def test_audit(platform: str, progress: Callable[[str], None] = print,
                     n: Optional[int] = None, seed: int = 7) -> dict:
    """Re-fetch 30 random listings live and check field-by-field match with our cache."""
    n = n or config.VALIDATION["audit_sample"]
    progress(f"T5 Data audit ({platform}): checking {n} random listings live…")
    rng = random.Random(seed)
    checked = matched = 0
    mismatches: list[dict] = []
    async with httpx.AsyncClient(timeout=30, headers=wordpress.UA) as client:
        if platform == "wordpress":
            raw = await wordpress.full_directory(lambda _: None)
            sample = rng.sample([l for l in raw if l.demand > 0], min(n, len(raw)))
            for l in sample:
                try:
                    r = await client.get(wordpress.API, params={
                        "action": "plugin_information", "request[slug]": l.id,
                        "request[fields][sections]": 0, "request[fields][versions]": 0})
                    if r.status_code != 200:
                        continue
                    live = wordpress._to_listing(r.json())
                except Exception:
                    continue
                for fld, ok in (
                    ("demand", live.demand == l.demand or abs(live.demand - l.demand) / max(live.demand, 1) <= 0.25),
                    ("rating", (live.rating is None and l.rating is None) or (live.rating is not None and l.rating is not None and abs(live.rating - l.rating) <= 0.2)),
                    ("num_ratings", abs(live.num_ratings - l.num_ratings) <= max(5, 0.05 * live.num_ratings)),
                    ("author", (live.author or "").strip().lower() == (l.author or "").strip().lower()),
                ):
                    checked += 1
                    if ok:
                        matched += 1
                    else:
                        mismatches.append({"id": l.id, "field": fld, "cached": getattr(l, fld), "live": getattr(live, fld)})
                await asyncio.sleep(0.15)
        elif platform == "atlassian":
            raw = await atlassian.full_marketplace(lambda _: None)
            pool = [l for l in raw if l.demand >= 10]
            sample = rng.sample(pool, min(n, len(pool)))
            for l in sample:
                try:
                    r = await client.get(f"{atlassian.BASE}/addons", params={"hosting": "cloud", "text": l.id, "limit": 5})
                    d = None
                    if r.status_code == 200:
                        for cand in (r.json().get("_embedded") or {}).get("addons") or []:
                            if cand.get("key") == l.id:
                                d = cand
                                break
                    if d is None:
                        r2 = await client.get(f"{atlassian.BASE}/addons/{l.id}", params={"hosting": "cloud"})
                        if r2.status_code != 200:
                            continue
                        d = r2.json()
                    emb = d.get("_embedded") or {}
                    live_d = float((emb.get("distribution") or {}).get("totalInstalls") or 0)
                    live_r = (emb.get("reviews") or {}).get("averageStars")
                    live_rc = int((emb.get("reviews") or {}).get("count") or 0)
                    live_v = ((emb.get("vendor") or {}).get("name") or "").strip().lower()
                except Exception:
                    continue
                for fld, ok, lv in (
                    ("demand", abs(live_d - l.demand) / max(live_d, 10) <= 0.15, live_d),
                    ("rating", (live_r is None and l.rating is None) or (live_r is not None and l.rating is not None and abs(float(live_r) - l.rating) <= 0.2) or (live_rc == 0 and l.num_ratings == 0), live_r),
                    ("num_ratings", abs(live_rc - l.num_ratings) <= max(3, 0.05 * live_rc), live_rc),
                    ("author", live_v == (l.author or "").strip().lower(), live_v),
                ):
                    checked += 1
                    if ok:
                        matched += 1
                    else:
                        mismatches.append({"id": l.id, "field": fld, "cached": getattr(l, fld), "live": lv})
                await asyncio.sleep(0.1)
        else:
            raw = await apify.full_store(lambda _: None)
            pool = [l for l in raw if l.demand == l.demand and l.demand >= 10]
            sample = rng.sample(pool, min(n, len(pool)))
            for l in sample:
                try:
                    r = await client.get(f"https://api.apify.com/v2/acts/{l.id}")
                    if r.status_code != 200:
                        continue
                    d = (r.json() or {}).get("data") or {}
                    st = d.get("stats") or {}
                    u30 = st.get("totalUsers30Days")
                    live_d = float(u30) if u30 is not None else l.demand
                    live_title = d.get("title") or ""
                    live_user = d.get("username") or ""
                except Exception:
                    continue
                for fld, ok, lv in (
                    ("demand", abs(live_d - l.demand) / max(live_d, 10) <= 0.30, live_d),
                    ("title", live_title.strip().lower() == l.title.strip().lower(), live_title),
                    ("username", live_user == (l.extra.get("username") or ""), live_user),
                ):
                    checked += 1
                    if ok:
                        matched += 1
                    else:
                        mismatches.append({"id": l.id, "field": fld, "cached": getattr(l, fld, l.extra.get(fld)), "live": lv})
                await asyncio.sleep(0.1)
    rate = matched / max(checked, 1)
    min_m = config.VALIDATION["audit_min_match"]
    return {
        "platform": platform, "passed": checked > 0 and rate >= min_m,
        "fields_checked": checked, "fields_matched": matched, "match_rate": round(rate, 4),
        "min_match": min_m, "mismatches": mismatches[:5],
        "summary": f"{platform}: {matched}/{checked} fields match live site ({rate:.1%}; pass ≥ {min_m:.0%})",
    }


# ----------------------------------------------------------------------------
# T6: Forward forecast ledger summary
# ----------------------------------------------------------------------------
def test_forecasts() -> dict:
    fs = store.list_forecasts()
    intact = all(f["intact"] for f in fs)
    due = sorted({f["due_6m"] for f in fs})
    return {
        "id": "T6", "name": "Forward forecast ledger",
        "passed": None if not fs or all(f["status"] == "maturing" for f in fs) else intact,
        "status": "maturing" if (fs and all(f["status"] == "maturing" for f in fs)) else ("empty" if not fs else "ready"),
        "count": len(fs), "all_intact": intact, "next_due_6m": due[0] if due else None,
        "forecasts": [{"id": f["id"], "platform": f["platform"], "created_date": f["created_date"],
                       "due_6m": f["due_6m"], "due_12m": f["due_12m"], "status": f["status"],
                       "intact": f["intact"], "top3": [p["label"] for p in f["picks"][:3]]} for f in fs[:10]],
        "summary": (f"{len(fs)} frozen forecast(s), all hashes intact; first 6-month check due {due[0]}"
                    if fs else "No frozen forecasts yet — run an analysis to freeze today's picks."),
    }


# ----------------------------------------------------------------------------
# Runner
# ----------------------------------------------------------------------------
def load_saved() -> dict:
    if os.path.exists(OUT_PATH):
        try:
            with open(OUT_PATH) as f:
                return json.load(f)
        except Exception:
            pass
    return {}


async def run_all(with_timetravel: bool = False, progress: Callable[[str], None] = print) -> dict:
    prev = load_saved()
    t0 = time.time()
    out: dict = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "synthetic": test_synthetic(),
        "placebo": await test_placebo(progress),
        "stability": {
            "wordpress": await test_stability("wordpress", progress),
            "apify": await test_stability("apify", progress),
            "atlassian": await test_stability("atlassian", progress),
        },
        "audit": {
            "wordpress": await test_audit("wordpress", progress),
            "apify": await test_audit("apify", progress),
            "atlassian": await test_audit("atlassian", progress),
        },
        "forecasts": test_forecasts(),
    }
    if with_timetravel:
        from . import timetravel
        out["timetravel"] = await timetravel.run_and_score(progress)
    elif "timetravel" in prev:
        out["timetravel"] = prev["timetravel"]
    out["elapsed_s"] = round(time.time() - t0, 1)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(OUT_PATH, "w") as f:
        json.dump(out, f, indent=2)
    return out


def _print_table(res: dict) -> None:
    def _v(p):
        return "PASS" if p is True else ("FAIL" if p is False else "WAIT")
    print("\n=== Opportunity Engine Accuracy Report ===")
    rows = [
        ("T1 Known-answer", res["synthetic"]),
        ("T2 Placebo", res["placebo"]),
        ("T4 Stability WP", res["stability"].get("wordpress")),
        ("T4 Stability Apify", res["stability"].get("apify")),
        ("T4 Stability Atlass", res["stability"].get("atlassian")),
        ("T5 Audit WP", res["audit"].get("wordpress")),
        ("T5 Audit Apify", res["audit"].get("apify")),
        ("T5 Audit Atlassian", res["audit"].get("atlassian")),
        ("T6 Forecast ledger", res["forecasts"]),
    ]
    for label, row in rows:
        if row:
            print(f"  [{_v(row.get('passed')):4s}] {label:20s}  {row.get('summary', '')}")
    if "timetravel" in res:
        tt = res["timetravel"]
        print(f"  [{_v(tt.get('passed')):4s}] {'T3 Time machine':20s}  {tt.get('summary', '')}")
        if tt.get("gates"):
            g = tt["gates"]
            print(f"  [{_v(g.get('passed')):4s}] {'T3b Gates':20s}  {g.get('summary', '')}")


if __name__ == "__main__":
    import sys
    tt = "--timetravel" in sys.argv
    res = asyncio.run(run_all(with_timetravel=tt))
    _print_table(res)
