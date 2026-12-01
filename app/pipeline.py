"""End-to-end pipeline: route → ingest → cluster → measure → gate → EV → explain → snapshot."""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from typing import Callable, Optional

from . import calibration, cohorts, config, ev, metrics, niches as niche_mod, reviews, store
from .adapters import apify, atlassian, hubspot, wordpress
from .models import Listing, Niche
from .router import route

ADAPTERS = {"wordpress": wordpress, "apify": apify, "atlassian": atlassian, "hubspot": hubspot}
TOP_CARDS = 5


def _fmt(n: float) -> str:
    if n >= 1e6:
        return f"{n / 1e6:.1f}M"
    if n >= 1e3:
        return f"{n / 1e3:.1f}k"
    return f"{n:.0f}"


def _listing_json(l: Listing) -> dict:
    return {"title": l.title, "url": l.url, "author": l.author, "demand": l.demand, "rating": l.rating,
            "num_ratings": l.num_ratings, "status": l.status, "momentum": l.momentum,
            "last_updated": l.last_updated.date().isoformat() if l.last_updated else None,
            "pricing": l.extra.get("pricing")}


def _playbook(n: Niche, platform: str) -> dict:
    m = n.metrics
    unit = config.ECONOMICS[platform]["unit"]
    themes = (n.unmet_needs or {}).get("themes") or []
    wa = (n.unmet_needs or {}).get("workarounds") or {}
    llm = (n.unmet_needs or {}).get("llm_needs") or []
    leader = m["leader"]
    c = m.get("cohort") or {}
    winners = c.get("winners") or []
    if wa.get("count", 0) > 0:
        wedge = (f"Eliminate the manual workaround users are already hacking around {leader['title']} "
                 f"({wa['count']} verified workaround review{'s' if wa['count'] != 1 else ''})")
    elif llm:
        wedge = f"Solve “{llm[0]['need']}” better than {leader['title']}"
    elif themes:
        wedge = f"Beat incumbents on “{themes[0]['theme']}” ({themes[0]['share']:.0%} of negative reviews)"
    elif m["abandoned_share"] >= 0.2:
        wedge = f"Replace abandoned listings holding {m['abandoned_share']:.0%} of demand with a maintained one"
    elif leader["status"] != "quality":
        wedge = f"Out-execute the {leader['status']} leader ({leader['title']}, {leader['share']:.0%} share)"
    elif winners:
        wedge = f"Study how {winners[0]['title']} broke in recently and target the adjacent sub-segment"
    else:
        wedge = "Specialize on a sub-segment the generalist leader serves poorly"
    e = n.ev
    odds = (f"{c['successes']}/{c['entrants']} recent entrants broke through"
            if c.get("entrants") else "no recent entrants — odds from platform average")
    thesis = (f"{_fmt(m['demand'])} {unit}, {m['underserved_share']:.0%} displaceable. "
              f"Odds ≈ {e['odds_p50']:.0%} ({odds}); if it works ≈ ${_fmt(e['if_works_mrr_p50'])}/mo.")
    template = [f"{w['title']} — {_fmt(w['demand'])} {unit}" + (f", added {w['added']}" if w.get("added") else "")
                for w in winners[:3]]
    test, kill = config.KILL_SWITCH[platform]
    if_pass = [
        "Ship v1 scoped to the wedge only (specialist over generalist); include a frictionless free tier or trial (Rule 27).",
        "Copy the distribution moves of the recent winners listed above (naming, keywords, predictable flat pricing).",
        "Reply to every user review within 24h (Hassan et al. 2018: developer replies make a rating upgrade ~6× more likely).",
        "Instrument real activation + repeat usage from day 1; log actual build hours and verdict in My tests.",
    ]
    return {"wedge": wedge, "thesis": thesis, "template": template, "test": test, "kill": kill,
            "if_pass_next_30d": if_pass}


def positioning_score(niche: dict, draft_text: str) -> dict:
    """Rule 29 (SMJ 2019 Optimal Distinctiveness): aim HIGH similarity to top performers,
    LOW similarity to typical/common listings in the niche."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    import numpy as np
    draft = (draft_text or "").strip()
    if len(draft) < 5:
        raise ValueError("Enter a draft title + tagline (at least 5 characters).")
    comps = niche.get("competitors") or []
    winners = ((niche.get("metrics") or {}).get("cohort") or {}).get("winners") or []
    # Top performers = top 2 incumbents + recent winners; typical = remaining competitors + niche label
    top_docs = [c["title"] for c in comps[:2]] + [w["title"] for w in winners[:3]]
    typ_docs = [c["title"] for c in comps[2:]] or [niche.get("label") or ""]
    if not top_docs:
        top_docs = [niche.get("label") or ""]
    corpus = [draft] + top_docs + typ_docs
    vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z0-9\-]+\b")
    try:
        X = vec.fit_transform(corpus)
    except ValueError:
        return {"sim_top": 0.0, "sim_typical": 0.0, "distinctiveness": 0.0, "verdict": "Too few words to score positioning."}
    dv = X[0]
    n_top = len(top_docs)
    s_top = float(np.mean((dv @ X[1:1 + n_top].T).toarray())) if n_top else 0.0
    s_typ = float(np.mean((dv @ X[1 + n_top:].T).toarray())) if len(typ_docs) else 0.0
    diff = s_top - s_typ
    if s_top >= 0.15 and diff >= 0.05:
        verdict = "Strong optimal distinctiveness: echoes top performers while standing apart from typical listings."
    elif s_top < 0.08:
        verdict = "Too distant from category leaders — buyers searching the niche's core terms may miss it."
    elif s_typ >= s_top:
        verdict = "Blends into the crowded middle — sharpen your wedge words so you sound distinct from look-alikes."
    else:
        verdict = "Moderate fit — keep core winner keywords, then add one concrete differentiator (e.g. auto-save, zero-bloat)."
    return {"sim_top": round(s_top, 3), "sim_typical": round(s_typ, 3),
            "distinctiveness": round(diff, 3), "verdict": verdict}


def _apply_loose_flags(ns: list[Niche]) -> None:
    multi = sorted(n.cohesion for n in ns if len(n.listings) > 1) or [1.0]
    cut = multi[len(multi) // 2] * config.LOOSE_COHESION_RATIO
    downgrade = {"HIGH": "MEDIUM", "MEDIUM": "LOW", "LOW": "LOW"}
    for n in ns:
        n.metrics["cohesion"] = n.cohesion
        n.metrics["loose"] = False
        if n.cohesion <= cut:
            n.metrics["loose"] = True
            n.flags.append("Loose niche (low text cohesion): listings may not compete directly")
            n.metrics["confidence"] = downgrade[n.metrics["confidence"]]


def baseline_scores(niches: list[Niche]) -> dict[str, dict[int, float]]:
    """Simple baseline rankers evaluated head-to-head against the engine in T3 (and used as the
    default ranking if T3 proves one beats the engine).

    - demand_only:  bigger total demand first
    - user_rule:    high demand / (quality incumbents + 1)
    - dawes_equal:  equal-weight average of z-scored log(demand), displaceable share, momentum, -quality
                    (Dawes 1979: 'improper' unit-weight linear models often match complex ones)
    """
    import numpy as np
    if not niches:
        return {"demand_only": {}, "user_rule": {}, "dawes_equal": {}}
    d = np.array([max(n.metrics["demand"], 1.0) for n in niches], dtype=float)
    q = np.array([n.metrics["quality_count"] for n in niches], dtype=float)
    u = np.array([n.metrics["underserved_share"] for n in niches], dtype=float)
    m = np.array([n.metrics["momentum"] if n.metrics.get("momentum") is not None else 1.0 for n in niches], dtype=float)

    def _z(x):
        sd = float(np.std(x))
        return (x - float(np.mean(x))) / sd if sd > 1e-12 else np.zeros_like(x)

    dawes = (_z(np.log(d)) + _z(u) + _z(m) - _z(q)) / 4.0
    return {
        "demand_only": {n.id: float(d[i]) for i, n in enumerate(niches)},
        "user_rule": {n.id: float(d[i] / (q[i] + 1.0)) for i, n in enumerate(niches)},
        "dawes_equal": {n.id: float(dawes[i]) for i, n in enumerate(niches)},
    }


def _load_validation() -> dict:
    import json, os
    p = os.path.join(os.path.dirname(__file__), "..", "data", "validate.json")
    if not os.path.exists(p):
        return {}
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return {}


async def run(url: str, focus: Optional[str], max_listings: Optional[int],
              progress: Callable[[str], None], *,
              seed: int = 0,
              preloaded_listings: Optional[list[Listing]] = None,
              preloaded_full_pool: Optional[list[Listing]] = None,
              preloaded_trends: Optional[dict[str, float]] = None,
              skip_persist: bool = False,
              skip_reviews: bool = False,
              return_internals: bool = False) -> dict:
    from . import clock
    t0 = time.time()
    target = route(url, focus)
    platform = target.platform
    adapter = ADAPTERS[platform]
    limit = min(max_listings or config.DEFAULT_MAX_LISTINGS[platform], config.HARD_MAX_LISTINGS)
    progress(f"Platform: {target.label}")

    if preloaded_listings is not None:
        listings = [l for l in preloaded_listings if l.demand > 0]
    else:
        listings = await adapter.ingest(target.mode, target.value, limit, progress)
        listings = [l for l in listings if l.demand > 0]
    progress(f"Ingested {len(listings):,} listings with non-zero demand")
    if len(listings) < 6:
        raise ValueError("Too few listings with measurable demand in this scope. Try a broader URL.")

    if platform == "apify":
        metrics.assign_apify_momentum(listings)
    elif platform == "atlassian":
        ranks = await atlassian.marketplace_ranks(progress)
        metrics.assign_atlassian_ranks(listings, ranks)

    progress("Clustering listings into niches (TF-IDF + k-means)")
    scope_words = set(re.findall(r"[a-z0-9]+", (target.value or "").lower())) if target.mode in ("search", "tag") else set()
    ns, model = await asyncio.to_thread(niche_mod.build_niches, listings, platform, seed, scope_words)
    progress(f"Formed {len(ns)} niches")

    if platform == "wordpress":
        if preloaded_trends is not None:
            metrics.assign_wp_momentum(listings, preloaded_trends)
        else:
            slugs = [l.id for n in ns for l in sorted(n.listings, key=lambda l: -l.demand)[:4]]
            trends = await wordpress.download_trends(slugs, progress)
            metrics.assign_wp_momentum(listings, trends)

    # Stage 1: cheap gates on the top-listing view
    for n in ns:
        metrics.measure(n, platform)
        metrics.apply_gates(n, platform)
    pre = [n for n in ns if n.passed]
    progress(f"Stage-1 gates: {len(pre)} niches survive, {len(ns) - len(pre)} killed")

    # Stage 2: measured entrant cohorts for survivors (the expensive, decisive step)
    plat = await cohorts.build(pre, model, platform, progress,
                               full_pool=preloaded_full_pool, save_snapshot=not skip_persist)
    prior = {} if skip_persist or clock.is_frozen() else store.prior_demand(platform, [l.id for l in listings])
    median_demand = sorted(n.metrics["demand"] for n in ns)[len(ns) // 2]
    oe = plat.get("owner_effect") or {}
    for n in ns:
        cohort = n.metrics.get("cohort")
        metrics.measure(n, platform)          # re-classify with new update dates (Apify)
        metrics.apply_gates(n, platform)
        if cohort:
            n.metrics["cohort"] = cohort
            metrics.apply_cohort_gates(n, platform, median_demand, owner_hurts=bool(oe.get("hurts")))
        cur = sum(l.demand for l in n.listings if l.id in prior)
        old = sum(prior[l.id][0] for l in n.listings if l.id in prior)
        if old > 0 and cur / max(n.metrics["demand"], 1) >= 0.5:
            n.metrics["snapshot_growth"] = cur / old - 1
            n.metrics["snapshot_age_days"] = max(prior[l.id][1] for l in n.listings if l.id in prior)
    _apply_loose_flags(ns)
    passed = [n for n in ns if n.passed]
    n_regime = sum(1 for n in ns if any(g.startswith('Rules changed') for g in n.gates_failed))
    progress(f"Stage-2 gates: {len(passed)} niches survive "
             f"({sum(1 for n in ns if any(g.startswith('Closed') for g in n.gates_failed))} closed to newcomers"
             + (f", {n_regime} in areas where the platform's rules changed" if n_regime else "") + ")")
    oe = plat.get("owner_effect") or {}
    n_owner = sum(1 for n in passed if n.metrics.get("owner_hazard"))
    if n_owner:
        action = "durability cut (harm measured)" if oe.get("hurts") else "flag only (no proven harm on this platform)"
        progress(f"Platform owner active or on its roadmap in {n_owner} surviving niche(s): {action}")

    if platform == "atlassian" and passed:
        progress("Measuring real monthly team prices from Atlassian /pricing/cloud/live")
        paid_keys = [l.id for n in passed for l in sorted(n.listings, key=lambda l: -l.demand)[:3]
                     if l.extra.get("payment") == "atlassian"]
        prices = await atlassian.niche_pricing(paid_keys, team_users=25)
        for n in passed:
            vals = sorted(prices[l.id] for l in n.listings if l.id in prices)
            if vals:
                n.metrics["measured_price_25u"] = vals[len(vals) // 2]
                n.metrics["price_min_25u"] = round(vals[0], 2)
                n.metrics["price_max_25u"] = round(vals[-1], 2)
                n.metrics["price_count"] = len(vals)
        n_priced = sum(1 for n in passed if n.metrics.get("measured_price_25u"))
        progress(f"Measured real 25-seat monthly prices for {n_priced}/{len(passed)} surviving niches")

    ev.simulate(ns, platform, plat)
    # Attach baseline ranks + check if T3 validation picked a simpler winner as default
    bs = baseline_scores(passed)
    val = {} if skip_persist or clock.is_frozen() else _load_validation()
    tt = (val.get("timetravel") or {}) if (val.get("timetravel") or {}).get("platform") == platform else {}
    active_ranker = tt.get("recommended_ranker") or "engine"
    ranker_labels = {
        "engine": f"P{config.RANK_BY_PERCENTILE} expected MRR (engine)",
        "user_rule": "High demand ÷ quality competitors (won time-machine test)",
        "demand_only": "Total demand (won time-machine test)",
        "dawes_equal": "Simple equal-weight average (won time-machine test)",
    }
    if active_ranker not in bs:
        active_ranker = "engine"
    for n in passed:
        n.ev["engine_rank"] = n.ev["rank"]
    if active_ranker != "engine":
        scores = bs[active_ranker]
        for r, n in enumerate(sorted(passed, key=lambda n: -scores[n.id]), start=1):
            n.ev["rank"] = r
            n.ev["active_score"] = scores[n.id]

    # T4 stability check: flag top niches that appeared in < 3 of 5 seeds in the last stability run
    stab = ((val.get("stability") or {}).get(platform) or {})
    hit_map = stab.get("niche_hits") or {}
    n_seeds = stab.get("seeds") or 0
    if hit_map and n_seeds >= 3:
        for n in passed:
            if n.ev["rank"] <= 10:
                hits = hit_map.get(n.label)
                if hits is not None and hits < 3:
                    n.metrics["unstable"] = True
                    n.flags.append(f"Unstable across random seeds ({hits}/{n_seeds} runs in top 10)")

    # Phase 2.1 / 2.5 / 5.4: Honest entry lanes after all structural & stability flags are attached
    for n in passed:
        metrics.assign_lane(n)
    lane_counts = {k: sum(1 for n in passed if n.metrics.get("lane") == k)
                   for k in ("safe_entry", "caution", "early_wave")}

    ranked = sorted(passed, key=lambda n: n.ev["rank"])
    top = ranked[:TOP_CARDS]
    # Also mine reviews for top-3 Safe Entry niches outside top-5 so the Safe Entry UI filter shows full cards
    safe_extra = [n for n in ranked[TOP_CARDS:] if n.metrics.get("lane") == "safe_entry"][:3]
    review_targets = top + safe_extra
    bt = plat.get("backtest") or {"status": "no data"}
    bias = ev.size_bias(ns)
    if bt.get("status") == "ok":
        progress(f"Backtest ({bt['entrants']:,} entrants, {bt['configs_tried']} configs tried, out-of-sample): "
                 f"AUC {bt['auc'] or float('nan'):.2f} vs {bt['auc_age_only'] or float('nan'):.2f} age-only — {bt['verdict']}")
    rb = config.REGIME_BREAKS.get(platform)
    regime = (store.regime_tracking(platform, rb["since"], config.TRACTION[platform]) | {"note_rule": rb["note"]}
              if rb and not clock.is_frozen() else None)
    tests_summary = calibration.summary(platform) if not skip_persist else {"tests": [], "counts": {"open": 0, "pass": 0, "kill": 0, "inconclusive": 0}, "calibration": {"active": False, "followups": 0, "needed": config.CALIBRATION_MIN_FOLLOWUPS, "multiplier": 1.0}, "pace_per_month": None}
    cal = tests_summary["calibration"]
    if bias:
        progress(f"Size bias: corr(log demand, EV) = {bias['corr_log_demand']:.2f}")

    if platform in ("wordpress", "atlassian") and review_targets and not skip_reviews:
        progress("Reading incumbents' recent reviews for the top & Safe Entry niches")
        slugs = [l.id for n in review_targets for l in sorted(n.listings, key=lambda l: -l.demand)[:4]]
        revs = await (wordpress.recent_reviews(slugs) if platform == "wordpress" else atlassian.recent_reviews(slugs))
        for n in review_targets:
            mine_for = {l.id: revs.get(l.id, []) for l in sorted(n.listings, key=lambda l: -l.demand)[:4]}
            await asyncio.to_thread(reviews.mine, n, mine_for)
    for n in ranked:
        n.playbook = _playbook(n, platform)

    if not skip_persist and not clock.is_frozen():
        store.save_snapshot(listings)
    run_id = uuid.uuid4().hex[:12]

    def niche_json(n: Niche) -> dict:
        comp = sorted(n.listings, key=lambda l: -l.demand)
        m = dict(n.metrics)
        if m.get("cohort"):
            m["cohort"] = {k: v for k, v in m["cohort"].items() if not k.startswith("_") and k != "winner_demands"}
        return {"id": n.id, "label": n.label, "keywords": n.keywords, "metrics": m,
                "gates_failed": n.gates_failed, "flags": n.flags, "ev": n.ev,
                "unmet_needs": n.unmet_needs, "structural_gaps": reviews.structural_gaps(n, platform),
                "playbook": n.playbook, "competitors": [_listing_json(l) for l in comp[:6]],
                "my_tests": calibration.niche_posterior(tests_summary["tests"], n.label, platform, cal)}

    ranked_j = [niche_json(n) for n in ranked]
    test_next = sorted(ranked_j, key=lambda n: n["ev"].get("test_next_rank", 999))[:3]
    result = {
        "run_id": run_id, "url": url, "platform": platform, "label": target.label,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(time.time() - t0, 1),
        "n_listings": len(listings), "n_niches": len(ns), "n_passed": len(passed),
        "lanes": lane_counts,
        "unit": config.ECONOMICS[platform]["unit"],
        "active_ranker": active_ranker,
        "top": [niche_json(n) for n in top],
        "ranked": ranked_j,
        "test_next": [{"label": n["label"], "test_next_rank": n["ev"]["test_next_rank"],
                       "rank": n["ev"]["rank"], "reservation_mrr": n["ev"]["reservation_mrr"]}
                      for n in test_next],
        "killed": [niche_json(n) for n in sorted((n for n in ns if not n.passed),
                                                 key=lambda n: -n.metrics["demand"])],
        "base_rates": {k: v for k, v in plat.items() if k not in ("winner_demands", "backtest")},
        "backtest": bt,
        "owner_effect": oe,
        "size_bias": bias,
        "regime": regime,
        "tests": {"counts": tests_summary["counts"], "calibration": cal,
                  "pace_per_month": tests_summary["pace_per_month"]},
        "assumptions": {
            "economics": config.ECONOMICS[platform], "gates": config.GATES[platform],
            "quality_definition": config.QUALITY[platform],
            "traction": f"≥{config.TRACTION[platform]:,} {config.ECONOMICS[platform]['unit']}",
            "entrant_window_days": config.ENTRANT_WINDOW_DAYS,
            "prior_strength": plat.get("k"),
            "closed_niche": config.CLOSED_NICHE,
            "displaceable_weight": config.DISPLACEABLE_WEIGHT,
            "platform_risk_penalty": config.PLATFORM_RISK_PENALTY,
            "owner_hazard_durability": config.OWNER_HAZARD_DURABILITY,
            "owner_recent_days": config.OWNER_RECENT_DAYS,
            "exit_profit_multiple": config.EXIT_PROFIT_MULTIPLE,
            "test_likelihood": config.TEST_LIKELIHOOD,
            "backtest_ci": config.BACKTEST_CI,
            "rank_by": ranker_labels[active_ranker],
            "simulations": config.SIMULATIONS,
            "snapshot_runs_available": bool(prior),
        },
    }
    if not skip_persist and not clock.is_frozen():
        store.save_run(run_id, url, platform, target.label, len(listings), result)
        store.save_forecast(run_id, platform, url, ranked_j)
    progress(f"Done in {result['elapsed_s']}s")
    if return_internals:
        result["_niches"] = ns
        result["_model"] = model
        result["_baselines"] = bs
    return result
