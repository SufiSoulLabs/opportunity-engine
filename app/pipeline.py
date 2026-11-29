"""End-to-end pipeline: route → ingest → cluster → measure → gate → EV → explain → snapshot."""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from typing import Callable, Optional

from . import config, ev, metrics, niches as niche_mod, reviews, store
from .adapters import apify, wordpress
from .models import Listing, Niche
from .router import route

ADAPTERS = {"wordpress": wordpress, "apify": apify}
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
    llm = (n.unmet_needs or {}).get("llm_needs") or []
    leader = m["leader"]
    if llm:
        wedge = f"Solve “{llm[0]['need']}” better than {leader['title']}"
    elif themes:
        wedge = f"Beat incumbents on “{themes[0]['theme']}” ({themes[0]['share']:.0%} of negative reviews)"
    elif m["abandoned_share"] >= 0.2:
        wedge = f"Replace abandoned listings holding {m['abandoned_share']:.0%} of demand with a maintained one"
    elif leader["status"] != "quality":
        wedge = f"Out-execute the {leader['status']} leader ({leader['title']}, {leader['share']:.0%} share)"
    else:
        wedge = "Specialize on a sub-segment the generalist leader serves poorly"
    mom = m["momentum"]
    thesis = (f"{_fmt(m['demand'])} {unit}, {m['underserved_share']:.0%} displaceable, "
              f"{m['quality_count']} quality incumbent(s)"
              + (f", momentum {mom:.2f}× platform median" if mom else ", momentum unmeasured") + ".")
    test, kill = config.KILL_SWITCH[platform]
    if_pass = [
        "Ship v1 scoped to the wedge only; no feature parity with the leader.",
        "Instrument activation + retention from day 1; log results via the Outcome form.",
        "Re-run this analysis in 30 days: confirm momentum held and no quality entrant appeared.",
    ]
    return {"wedge": wedge, "thesis": thesis, "test": test, "kill": kill, "if_pass_next_30d": if_pass}


async def run(url: str, focus: Optional[str], max_listings: Optional[int],
              progress: Callable[[str], None]) -> dict:
    t0 = time.time()
    target = route(url, focus)
    platform = target.platform
    adapter = ADAPTERS[platform]
    limit = min(max_listings or config.DEFAULT_MAX_LISTINGS[platform], config.HARD_MAX_LISTINGS)
    progress(f"Platform: {target.label}")

    listings = await adapter.ingest(target.mode, target.value, limit, progress)
    listings = [l for l in listings if l.demand > 0]
    progress(f"Ingested {len(listings):,} listings with non-zero demand")
    if len(listings) < 6:
        raise ValueError("Too few listings with measurable demand in this scope. Try a broader URL.")

    if platform == "apify":
        metrics.assign_apify_momentum(listings)

    progress("Clustering listings into niches (TF-IDF + k-means)")
    scope_words = set(re.findall(r"[a-z0-9]+", (target.value or "").lower())) if target.mode in ("search", "tag") else set()
    ns = await asyncio.to_thread(niche_mod.build_niches, listings, platform, 0, scope_words)
    progress(f"Formed {len(ns)} niches")

    if platform == "wordpress":
        slugs = [l.id for n in ns for l in sorted(n.listings, key=lambda l: -l.demand)[:4]]
        trends = await wordpress.download_trends(slugs, progress)
        metrics.assign_wp_momentum(listings, trends)

    # Measured growth from our own snapshots (compounds with every run)
    prior = store.prior_demand(platform, [l.id for l in listings])
    for n in ns:
        metrics.measure(n, platform)
        metrics.apply_gates(n, platform)
        cur = sum(l.demand for l in n.listings if l.id in prior)
        old = sum(prior[l.id][0] for l in n.listings if l.id in prior)
        if old > 0 and cur / max(n.metrics["demand"], 1) >= 0.5:
            n.metrics["snapshot_growth"] = cur / old - 1
            n.metrics["snapshot_age_days"] = max(prior[l.id][1] for l in n.listings if l.id in prior)
    passed = [n for n in ns if n.passed]
    # Loose clusters (cohesion well below the median) are likely catch-alls: flag + downgrade confidence
    multi = sorted(n.cohesion for n in ns if len(n.listings) > 1) or [1.0]
    cut = multi[len(multi) // 2] * config.LOOSE_COHESION_RATIO
    downgrade = {"HIGH": "MEDIUM", "MEDIUM": "LOW", "LOW": "LOW"}
    for n in ns:
        n.metrics["cohesion"] = n.cohesion
        if n.cohesion <= cut:
            n.flags.append("Loose niche (low text cohesion): listings may not compete directly")
            n.metrics["confidence"] = downgrade[n.metrics["confidence"]]
    progress(f"Gates: {len(passed)} niches survive, {len(ns) - len(passed)} killed")

    ev.simulate(ns, platform)
    ranked = sorted(passed, key=lambda n: n.ev["rank"])
    top = ranked[:TOP_CARDS]

    if platform == "wordpress" and top:
        progress("Reading incumbents' recent reviews for the top niches")
        slugs = [l.id for n in top for l in sorted(n.listings, key=lambda l: -l.demand)[:4]]
        revs = await wordpress.recent_reviews(slugs)
        for n in top:
            mine_for = {l.id: revs.get(l.id, []) for l in sorted(n.listings, key=lambda l: -l.demand)[:4]}
            await asyncio.to_thread(reviews.mine, n, mine_for)
    for n in top:
        n.playbook = _playbook(n, platform)

    store.save_snapshot(listings)
    run_id = uuid.uuid4().hex[:12]

    def niche_json(n: Niche) -> dict:
        comp = sorted(n.listings, key=lambda l: -l.demand)
        return {"id": n.id, "label": n.label, "keywords": n.keywords, "metrics": n.metrics,
                "gates_failed": n.gates_failed, "flags": n.flags, "ev": n.ev,
                "unmet_needs": n.unmet_needs, "structural_gaps": reviews.structural_gaps(n, platform),
                "playbook": n.playbook, "competitors": [_listing_json(l) for l in comp[:6]]}

    result = {
        "run_id": run_id, "url": url, "platform": platform, "label": target.label,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(time.time() - t0, 1),
        "n_listings": len(listings), "n_niches": len(ns), "n_passed": len(passed),
        "unit": config.ECONOMICS[platform]["unit"],
        "top": [niche_json(n) for n in top],
        "ranked": [niche_json(n) for n in ranked],
        "killed": [niche_json(n) for n in sorted((n for n in ns if not n.passed),
                                                 key=lambda n: -n.metrics["demand"])],
        "assumptions": {
            "economics": config.ECONOMICS[platform], "gates": config.GATES[platform],
            "quality_definition": config.QUALITY[platform],
            "displaceable_weight": config.DISPLACEABLE_WEIGHT,
            "platform_risk_penalty": config.PLATFORM_RISK_PENALTY,
            "rank_by": f"P{config.RANK_BY_PERCENTILE} month-12 MRR",
            "simulations": config.SIMULATIONS,
            "snapshot_runs_available": bool(prior),
        },
    }
    store.save_run(run_id, url, platform, target.label, len(listings), result)
    progress(f"Done in {result['elapsed_s']}s")
    return result
