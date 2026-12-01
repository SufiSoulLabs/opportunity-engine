"""Deterministic measurement of every niche. No LLM touches anything in here."""
from __future__ import annotations

import math
import re
from statistics import median
from typing import Optional

from . import config
from .adapters.wordpress import days_since
from .models import Listing, Niche


# ----------------------------------------------------------------------------
# Listing level
# ----------------------------------------------------------------------------
def classify_listing(l: Listing) -> str:
    q = config.QUALITY[l.platform]
    rated = l.rating is not None and l.num_ratings >= q["min_ratings"]
    if l.platform in ("wordpress", "atlassian", "hubspot"):
        age = days_since(l.last_updated)
        if age is not None and age > config.ABANDONED_DAYS:
            return "abandoned"
        # Atlassian Connect reaches End of Support Jan 2027 (25% fee vs 0% for Forge up to $1M):
        # legacy Connect incumbents are migration-vulnerable rather than entrenched quality.
        if l.platform == "atlassian" and l.extra.get("connect"):
            return "weak"
        fresh = (age is None and l.platform == "hubspot") or (age is not None and age <= q["max_days_since_update"])
        if rated and l.rating >= q["min_rating"] and fresh:
            return "quality"
    else:  # apify
        if l.extra.get("notice", "NONE") != "NONE":
            return "abandoned"
        age = days_since(l.last_updated)
        if age is not None and age > config.ABANDONED_DAYS:
            return "abandoned"
        if rated and l.rating >= q["min_rating"]:
            return "quality"
    if rated and l.rating < config.WEAK_RATING:
        return "weak"
    if rated:
        return "mixed"
    return "unproven"


def _clip(x: float, lo: float = 0.2, hi: float = 5.0) -> float:
    return max(lo, min(hi, x))


def assign_apify_momentum(listings: list[Listing]) -> None:
    """Momentum = recent-user ratios normalized to the platform median (1.0 = typical)."""
    r30 = [(l, l.extra["users30"] / l.extra["users90"]) for l in listings if l.extra.get("users90", 0) >= 20]
    r7 = [(l, l.extra["users7"] / l.extra["users30"]) for l in listings if l.extra.get("users30", 0) >= 10]
    if not r30:
        return
    m30 = median(r for _, r in r30) or 1e-9
    m7 = (median(r for _, r in r7) or 1e-9) if r7 else None
    idx7 = {id(l): r / m7 for l, r in r7} if m7 else {}
    for l, r in r30:
        a = r / m30
        b = idx7.get(id(l))
        l.momentum = _clip(math.sqrt(a * b) if b else a)


def assign_wp_momentum(listings: list[Listing], trends: dict[str, float]) -> None:
    if not trends:
        return
    med = median(trends.values()) or 1e-9
    for l in listings:
        if l.id in trends:
            l.momentum = _clip(trends[l.id] / med)


def assign_atlassian_ranks(listings: list[Listing], ranks: dict[str, dict[str, int]]) -> None:
    """Attach official Atlassian Cloud top-500 trending & top-grossing ranks to listings."""
    tr = ranks.get("trending") or {}
    tg = ranks.get("top_grossing") or {}
    for l in listings:
        if l.id in tr:
            l.extra["trending_rank"] = int(tr[l.id])
        if l.id in tg:
            l.extra["top_grossing_rank"] = int(tg[l.id])


# ----------------------------------------------------------------------------
# Niche level
# ----------------------------------------------------------------------------
def _wgeo(pairs: list[tuple[float, float]]) -> Optional[float]:
    tw = sum(w for _, w in pairs)
    if tw <= 0:
        return None
    return math.exp(sum(w * math.log(v) for v, w in pairs) / tw)


def platform_risk(niche: Niche, platform: str) -> tuple[str, list[str]]:
    top = sorted(niche.listings, key=lambda l: -l.demand)[:8]
    hay = " ".join(niche.keywords + [l.title for l in top]).lower()
    hits: dict[str, list[str]] = {"HIGH": [], "MEDIUM": []}
    for level, words in config.PLATFORM_RISK_KEYWORDS.get(platform, {}).items():
        for w in words:
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", hay):
                hits[level].append(w)
    if hits["HIGH"]:
        return "HIGH", hits["HIGH"]
    if hits["MEDIUM"]:
        return "MEDIUM", hits["MEDIUM"]
    return "LOW", []


def _author_key(l: Listing) -> str:
    return (l.author or l.extra.get("username") or "").strip().lower()


def _clone_density(L: list[Listing]) -> float:
    """Fraction of listings with a title-token Jaccard >= CLONE_JACCARD match from another publisher."""
    if len(L) < 2:
        return 0.0
    toks = [set(re.findall(r"[a-z0-9]{2,}", l.title.lower())) for l in L]
    pubs = [_author_key(l) for l in L]
    clones = 0
    for i in range(len(L)):
        if len(toks[i]) < 2:
            continue
        for j in range(len(L)):
            if i == j or (pubs[i] and pubs[i] == pubs[j]) or len(toks[j]) < 2:
                continue
            jac = len(toks[i] & toks[j]) / len(toks[i] | toks[j])
            if jac >= config.CLONE_JACCARD:
                clones += 1
                break
    return clones / len(L)


# v5.5: Solo-AI buildability diagnostic (BigIdeasDB buildability principle — strictly diagnostic)
_BUILD_HEAVY = (
    "two-way", "sync", "migration", "migrate", "backup", "restore", "sso", "saml", "oauth",
    "ldap", "active directory", "security", "vulnerability", "vulnerabilities", "compliance",
    "audit", "crm", "salesforce", "hubspot", "zendesk", "helpdesk", "erp", "accounting",
    "connector", "continuous integration", "ci/cd", "deployments", "mobile", "video", "email server",
)
_BUILD_FAST = (
    "dashboard", "chart", "charts", "gadget", "gadgets", "report", "reports", "export",
    "pdf", "csv", "excel", "poker", "estimation", "capacity", "time tracking", "timesheet",
    "worklog", "tracker", "dependency", "dependencies", "links", "checklist", "template",
    "templates", "board", "boards", "kanban", "calendar", "table", "tables", "field",
    "fields", "macro", "diagram", "diagramming", "math", "latex", "equations", "theme",
    "themes", "style", "styles", "calculator", "form", "forms", "timer", "okr",
)


def classify_buildability(niche: Niche, platform: str) -> tuple[str, str]:
    """Estimate solo+AI MVP build complexity (FAST 1-2d | MEDIUM 1w | HEAVY weeks) from niche terms."""
    text = f"{niche.label} {' '.join(niche.keywords or [])}".lower()
    heavy_hits = [w for w in _BUILD_HEAVY if _has_word(text, w)]
    fast_hits = [w for w in _BUILD_FAST if _has_word(text, w)]
    if heavy_hits:
        return ("HEAVY", f"Heavy infra / external sync or compliance ({', '.join(heavy_hits[:3])}) — weeks + higher maintenance")
    if fast_hits or platform == "apify":
        why = f"UI / reporting / workflow layer over native data ({', '.join(fast_hits[:3])})" if fast_hits else "Single-script actor build"
        return ("FAST", f"{why} — ideal 1-2 day solo+AI MVP")
    return ("MEDIUM", "Moderate custom workflow — ~1 week solo+AI MVP")


def measure(niche: Niche, platform: str) -> dict:
    L = niche.listings
    for l in L:
        l.status = classify_listing(l)
    D = sum(l.demand for l in L)
    shares = sorted((l.demand / D for l in L), reverse=True) if D > 0 else []
    hhi = sum(s * s for s in shares) if shares else 1.0
    quality = [l for l in L if l.status == "quality"]
    displaceable = sum(l.demand * config.DISPLACEABLE_WEIGHT[l.status] for l in L)

    def dshare(pred) -> float:
        return (sum(l.demand for l in L if pred(l)) / D) if D > 0 else 0.0

    mom_pairs = [(l.momentum, l.demand) for l in L if l.momentum and l.demand > 0]
    coverage = (sum(w for _, w in mom_pairs) / D) if D > 0 else 0.0
    momentum = _wgeo(mom_pairs) if coverage >= 0.3 else None

    pubs = {_author_key(l) for l in L if _author_key(l)}
    top10 = sorted(L, key=lambda l: -l.demand)[:10]
    dated_top10 = [l for l in top10 if l.added is not None]
    p1_12 = (sum(1 for l in dated_top10 if (days_since(l.added) or 99999) <= 365) / len(dated_top10)) if len(dated_top10) >= min(5, len(top10)) and dated_top10 else None
    p1_24 = (sum(1 for l in dated_top10 if (days_since(l.added) or 99999) <= 730) / len(dated_top10)) if len(dated_top10) >= min(5, len(top10)) and dated_top10 else None

    leader = max(L, key=lambda l: l.demand)
    top3_share = sum(shares[:3])
    monopoly = bool(top3_share >= config.MONOPOLY_TOP3_SHARE
                    or (len(L) >= config.MONOPOLY_MIN_LISTINGS and hhi >= config.MONOPOLY_HHI))
    clone_d = _clone_density(L)
    hay = _niche_text(niche)
    host_terms = [t for t in config.HOST_ABSORPTION_TERMS.get(platform, []) if _has_word(hay, t)]
    # Rule 30 (switching cost assumption/diagnostic): Apify scrapers default LOW unless flagged HIGH
    sw_hi = [t for t in config.SWITCHING_COST_TERMS["HIGH"] if _has_word(hay, t)]
    sw_lo = [t for t in config.SWITCHING_COST_TERMS["LOW"] if _has_word(hay, t)]
    if sw_hi and not sw_lo:
        sw_cost, sw_terms = "HIGH", sw_hi[:3]
    elif sw_lo or platform == "apify":
        sw_cost, sw_terms = "LOW", sw_lo[:3]
    else:
        sw_cost, sw_terms = "MEDIUM", []
    # Rules 26 & 31: generalist all-in-one suites among top-3 leaders -> specialist wedge
    top3_ls = top10[:3]
    gen_d = sum(l.demand for l in top3_ls
                if any(_has_word(f"{l.title} {l.text[:250]}".lower(), t) for t in config.GENERALIST_SUITE_TERMS))
    gen_share = gen_d / max(sum(l.demand for l in top3_ls), 1.0) if top3_ls else 0.0

    m: dict = {
        "listings": len(L),
        "independent_publishers": len(pubs),
        "demand": D,
        "top3_share": top3_share,
        "hhi": hhi,
        "monopoly_lockin": monopoly,
        "clone_density": round(clone_d, 3),
        "page1_newcomer_share_12m": round(p1_12, 3) if p1_12 is not None else None,
        "page1_newcomer_share_24m": round(p1_24, 3) if p1_24 is not None else None,
        "host_absorption_terms": host_terms,
        "switching_cost": sw_cost,
        "switching_cost_terms": sw_terms,
        "generalist_share": round(gen_share, 3),
        "effective_competitors": 1.0 / hhi if hhi > 0 else len(L),
        "quality_count": len(quality),
        "quality_demand_share": dshare(lambda l: l.status == "quality"),
        "displaceable_demand": displaceable,
        "underserved_share": displaceable / D if D > 0 else 0.0,
        "abandoned_share": dshare(lambda l: l.status == "abandoned"),
        "gap_ratio": D / (1 + len(quality)),
        "momentum": momentum,
        "momentum_coverage": coverage,
        "leader": {"title": leader.title, "url": leader.url, "demand": leader.demand,
                   "rating": leader.rating, "num_ratings": leader.num_ratings, "status": leader.status,
                   "share": leader.demand / D if D > 0 else 0},
        "status_counts": {s: sum(1 for l in L if l.status == s)
                          for s in ("quality", "mixed", "unproven", "weak", "abandoned")},
    }

    rated = [l for l in L if l.rating is not None and l.num_ratings > 0]
    if platform == "wordpress":
        tot = sum(sum(int(v) for v in (l.extra.get("ratings") or {}).values()) for l in L)
        neg = sum(int((l.extra.get("ratings") or {}).get(k, 0)) for l in L for k in ("1", "2"))
        thr = sum(l.extra.get("support_threads", 0) for l in L)
        res = sum(l.extra.get("support_threads_resolved", 0) for l in L)
        m["negative_review_share"] = neg / tot if tot else None
        m["unresolved_support_share"] = (1 - res / thr) if thr >= 10 else None
        m["new_entrant_share"] = dshare(lambda l: (days_since(l.added) or 99999) <= 3 * 365)
    else:
        m["negative_review_share"] = None
        if rated:
            w = sum(l.demand for l in rated) or 1
            m["avg_rating"] = sum(l.rating * l.demand for l in rated) / w
        if platform == "atlassian":
            m["new_entrant_share"] = dshare(lambda l: (days_since(l.added) or 99999) <= 3 * 365)
            m["trending_count"] = sum(1 for l in L if l.extra.get("trending_rank"))
            m["top_grossing_count"] = sum(1 for l in L if l.extra.get("top_grossing_rank"))
            m["top_grossing_share"] = dshare(lambda l: bool(l.extra.get("top_grossing_rank")))
            top5_ls = top10[:5]
            m["free_top5_share"] = (round(sum(1 for l in top5_ls if l.extra.get("payment") == "free") / len(top5_ls), 3)
                                    if top5_ls else None)
        else:
            m["new_entrant_share"] = dshare(
                lambda l: l.extra.get("users_total", 0) <= 1.5 * max(l.extra.get("users90", 0), 1))
        models: dict[str, int] = {}
        for l in L:
            pm = l.extra.get("pricing", {}).get("model", "FREE")
            models[pm] = models.get(pm, 0) + 1
        m["pricing_models"] = models
        ppk = [l.extra["pricing"].get("usd_per_1k_events") or l.extra["pricing"].get("usd_per_1k_results")
               for l in L if l.extra.get("pricing")]
        ppk = [p for p in ppk if p]
        m["median_usd_per_1k"] = median(ppk) if ppk else None
        m["paid_share"] = dshare(lambda l: l.extra.get("pricing", {}).get("model", "FREE") != "FREE")
        if platform == "apify":
            paid_m = [l.extra.get("pricing", {}).get("model", "FREE") for l in L
                      if l.extra.get("pricing", {}).get("model", "FREE") != "FREE"]
            per_use = sum(1 for pm in paid_m if pm in ("PAY_PER_EVENT", "PRICE_PER_DATASET_ITEM"))
            m["per_usage_only"] = bool(len(paid_m) >= 3 and (per_use / len(paid_m)) >= 0.80)

    b_tier, b_reason = classify_buildability(niche, platform)
    m["buildability"] = b_tier
    m["buildability_reason"] = b_reason

    # v5.6: Late-Mover Contestability (arXiv:2608.23771v1 — late movers beat early movers in 88% of contestable B2B categories)
    dated_ls = sorted([l for l in L if l.added is not None], key=lambda l: l.added)
    if len(dated_ls) >= 6:
        half = len(dated_ls) // 2
        newer_share = sum(l.demand for l in dated_ls[half:]) / max(sum(l.demand for l in dated_ls), 1.0)
        q = max(2, len(dated_ls) // 4)
        q1_r = [l.rating for l in dated_ls[:q] if l.rating is not None and l.num_ratings > 0]
        q4_r = [l.rating for l in dated_ls[-q:] if l.rating is not None and l.num_ratings > 0]
        r_diff = round((sum(q4_r) / len(q4_r)) - (sum(q1_r) / len(q1_r)), 2) if (q1_r and q4_r) else None
        if newer_share >= 0.20 or (r_diff is not None and r_diff >= 0.30 and newer_share >= 0.08):
            cont = "CONTESTABLE"
        elif newer_share < 0.05 and (r_diff is None or r_diff <= 0.0):
            cont = "ENTRENCHED"
        else:
            cont = "MIXED"
        m["contestability"] = cont
        m["late_mover_demand_share"] = round(newer_share, 3)
        m["late_mover_rating_diff"] = r_diff
    else:
        m["contestability"] = None
        m["late_mover_demand_share"] = None
        m["late_mover_rating_diff"] = None

    level, words = platform_risk(niche, platform)
    m["platform_risk"] = level
    m["platform_risk_terms"] = words

    if momentum is not None and len(L) >= 5:
        m["confidence"] = "HIGH"
    elif momentum is not None or len(L) >= 5:
        m["confidence"] = "MEDIUM"
    else:
        m["confidence"] = "LOW"
    niche.metrics = m
    return m


# ----------------------------------------------------------------------------
# Gates
# ----------------------------------------------------------------------------
def apply_gates(niche: Niche, platform: str) -> list[str]:
    g = config.GATES[platform]
    m = niche.metrics
    unit = config.ECONOMICS[platform]["unit"]
    failed = []
    if m["listings"] < g["min_listings"]:
        failed.append(f"Too few listings ({m['listings']} < {g['min_listings']}) to call it a niche")
    if 0 < m.get("independent_publishers", 0) < config.MIN_INDEPENDENT_PUBLISHERS:
        failed.append(f"Too few independent publishers ({m['independent_publishers']} < {config.MIN_INDEPENDENT_PUBLISHERS}) — one or two vendors dominate")
    if m["demand"] < g["min_demand"]:
        failed.append(f"Demand below floor ({m['demand']:,.0f} < {g['min_demand']:,} {unit})")
    if m["momentum"] is not None and m["momentum"] < g["min_momentum"]:
        failed.append(f"Shrinking: momentum {m['momentum']:.2f}× platform median (< {g['min_momentum']})")
    saturated = (m["underserved_share"] < g["saturated_underserved_share"]
                 and m["quality_count"] >= g["saturated_min_quality"])
    m["saturated"] = saturated
    if config.STRICT_PLATFORM_RISK_GATE and m["platform_risk"] == "HIGH":
        failed.append(f"Platform risk HIGH ({', '.join(m['platform_risk_terms'])})")

    # Builder profile (solo, no capital, AI-built): needs partners/licenses/money -> out
    hay = _niche_text(niche)
    blockers = [w for w in config.BUILDER_BLOCKERS.get(platform, []) if _has_word(hay, w)]
    if blockers:
        failed.append(f"Needs partnerships/licensing a no-capital solo builder lacks ({', '.join(blockers[:3])})")
    leader = max(niche.listings, key=lambda l: l.demand)
    brand = [w for w in re.findall(r"[a-z0-9]+", (leader.author or "").lower())
             if len(w) >= 4 and w not in _GENERIC_AUTHOR_WORDS]
    b = brand[0] if brand else ""
    others = sum(1 for l in niche.listings if l is not leader and b and _has_word(l.title.lower(), b))
    first_party = bool(b and _has_word(leader.title.lower(), b) and others >= 3
                       and not (platform == "apify" and b == "apify")
                       and not (platform == "atlassian" and b == "atlassian"))
    m["leader_first_party"] = first_party
    if first_party and m["leader"]["share"] >= config.GATE_FIRST_PARTY_LEADER_SHARE:
        failed.append(f"Led by a first-party/official product ({leader.author}, "
                      f"{m['leader']['share']:.0%} share): its users are rarely displaceable")

    # Regime break (Apify 2026-11-19): crowded areas hide low-usage newcomers from Store search,
    # so historical newcomer odds overstate today's. Gated for a solo builder with no budget.
    rb = config.REGIME_BREAKS.get(platform)
    m["regime"] = None
    if rb:
        hits: dict[str, int] = {}
        for l in niche.listings:
            for c in set(l.extra.get("categories") or []) & rb["categories"]:
                hits[c] = hits.get(c, 0) + 1
        crowded = sum(1 for l in niche.listings if set(l.extra.get("categories") or []) & rb["categories"])
        share = crowded / len(niche.listings) if niche.listings else 0.0
        if share >= config.REGIME_MIN_SHARE:
            top = [c.replace("_", " ").lower() for c, _ in sorted(hits.items(), key=lambda kv: -kv[1])[:2]]
            m["regime"] = {"share": share, "areas": top, "since": rb["since"]}
            if rb.get("gate"):
                failed.append(f"Rules changed {rb['since']}: {share:.0%} of listings are in Apify's crowded areas "
                              f"({', '.join(top)}), where Store search now hides new low-usage Actors. "
                              "Past newcomer odds no longer apply")

    # Owner roadmap (curated): the platform has said it is building this
    roadmap = [t for t in config.OWNER_ROADMAP_TERMS.get(platform, []) if _has_word(hay, t)]
    m["owner_roadmap_terms"] = roadmap
    niche.gates_failed = failed

    flags = []
    if m.get("monopoly_lockin"):
        flags.append(f"Monopoly lock-in: top-3 hold {m['top3_share']:.0%} (HHI {m['hhi']:.2f}) — diagnostic warning")
    if m.get("page1_newcomer_share_24m") == 0.0:
        flags.append("Page-1 lock-in: 0% of top-10 demand leaders launched in the last 24 months")
    if (m.get("clone_density") or 0.0) >= config.CLONE_DENSITY_FLAG:
        flags.append(f"High clone density: {m['clone_density']:.0%} look-alike titles across publishers — commodity pricing risk")
    if m.get("host_absorption_terms"):
        flags.append(f"Host absorption risk: tied to {', '.join(m['host_absorption_terms'][:3])}, which can absorb add-on features")
    if (m.get("generalist_share") or 0.0) >= 0.50:
        flags.append(f"Generalist suites hold {m['generalist_share']:.0%} of top-3 demand — enter as a sharp single-job specialist, not feature-parity")
    if m.get("switching_cost") == "HIGH" and m["abandoned_share"] >= 0.10:
        flags.append("High switching cost (est.) — abandoned incumbents are sticky unless you ship a 1-click importer")
    if m.get("per_usage_only"):
        flags.append("Paid incumbents charge per-event/result only — a predictable flat tier may be a pricing wedge")
    if saturated:
        flags.append(f"Crowded: {m['quality_count']} quality incumbents hold {1 - m['underserved_share']:.0%} of demand "
                     "(flag only — v4 time machine showed crowded areas still allow sub-niche newcomers)")
    if platform == "atlassian":
        conn_share = sum(l.demand for l in niche.listings if l.extra.get("connect")) / max(m["demand"], 1)
        m["connect_share"] = conn_share
        if conn_share >= 0.15:
            flags.append(f"Legacy Connect apps hold {conn_share:.0%} of demand (Connect ends Jan 2027, 25% fee vs 0% for Forge up to $1M)")
    if m["momentum"] is None:
        flags.append("Momentum not measurable (low coverage) — assumed neutral, wider range")
    if m["platform_risk"] != "LOW":
        flags.append(f"Platform risk {m['platform_risk']}: {', '.join(m['platform_risk_terms'])}")
    if m["abandoned_share"] >= 0.25:
        flags.append(f"{m['abandoned_share']:.0%} of demand sits on abandoned listings")
    if m["leader"]["share"] >= 0.7:
        flags.append(f"One listing holds {m['leader']['share']:.0%} of demand — metrics mostly describe that product")
    if m["leader"]["status"] in ("weak", "abandoned"):
        flags.append(f"Leader is {m['leader']['status']} ({m['leader']['share']:.0%} share)")
    if platform == "apify" and (leader.author or "").strip().lower() == "apify" and m["leader"]["share"] >= 0.3:
        flags.append("Leader is built by Apify itself (platform owner competes here)")
    elif first_party and m["leader"]["share"] >= 0.3:
        flags.append(f"Leader looks first-party/official ({leader.author})")
    niche.flags = flags
    return failed


def apply_cohort_gates(niche: Niche, platform: str, platform_median_demand: float,
                       owner_hurts: Optional[bool] = None) -> None:
    """Closed niche = many recent entrants and none broke through. Untested = few tried."""
    c = niche.metrics.get("cohort")
    if not c:
        return
    unit = config.ECONOMICS[platform]["unit"]
    thr = config.TRACTION[platform]
    recent_owner = c.get("owner_recent") or []
    roadmap = niche.metrics.get("owner_roadmap_terms") or []
    niche.metrics["owner_hazard"] = bool(recent_owner or roadmap)
    cut_note = (". Store data confirms owner entry hurts newcomers; durability is cut"
                if owner_hurts is not False else
                ". Flag only (no durability cut — store data shows no clear harm to newcomers yet)")
    if recent_owner:
        niche.flags.insert(0, f"Platform owner entered recently: {recent_owner[0]['title']}"
                              + (f" (added {recent_owner[0]['added']})" if recent_owner[0].get("added") else "")
                              + (f" +{len(recent_owner) - 1} more" if len(recent_owner) > 1 else "")
                              + cut_note)
    elif roadmap:
        niche.flags.insert(0, f"On the platform owner's roadmap ({', '.join(roadmap)})" + cut_note)
    if (c.get("expected", 0) >= config.CLOSED_NICHE["min_expected"]
            and c.get("obs", c["successes"]) <= config.CLOSED_NICHE["max_successes"]):
        niche.gates_failed.append(f"Closed: {c['successes']}/{c['entrants']} recent entrants reached "
                                  f"{thr:,} {unit} (an average niche would have produced "
                                  f"{c['expected']:.1f}) — incumbents keep winning")
    if c["entrants"] < config.UNTESTED_MAX_ENTRANTS:
        niche.metrics["untested"] = True
        if niche.metrics["demand"] >= platform_median_demand:
            niche.flags.insert(0, f"White space: above-median demand but only {c['entrants']} recent "
                                  "entrant(s). Check for a hidden barrier (API access, ToS, complexity) first")
        else:
            niche.flags.append(f"Untested: only {c['entrants']} recent entrant(s) — odds come from the platform average")
        downgrade = {"HIGH": "MEDIUM", "MEDIUM": "LOW", "LOW": "LOW"}
        niche.metrics["confidence"] = downgrade[niche.metrics["confidence"]]


def assign_lane(niche: Niche) -> str:
    """Phase 2.1/2.5/5.4: Honest entry lane — never override a structural warning with 'safe_entry'."""
    m = niche.metrics
    c = m.get("cohort") or {}
    reasons: list[str] = []
    if c.get("entrants", 0) < config.UNTESTED_MAX_ENTRANTS:
        m["lane"] = "early_wave"
        m["lane_reasons"] = [f"tiny recent cohort ({c.get('entrants', 0)} < {config.UNTESTED_MAX_ENTRANTS})"]
        return "early_wave"
    if m.get("monopoly_lockin"):
        reasons.append("monopoly lock-in")
    if m.get("page1_newcomer_share_24m") == 0.0:
        reasons.append("0% Page-1 newcomers (24m)")
    if (m.get("clone_density") or 0.0) >= config.CLONE_DENSITY_FLAG:
        reasons.append("high clone density")
    if m.get("platform_risk") == "HIGH":
        reasons.append("high platform risk")
    if m.get("owner_hazard"):
        reasons.append("platform owner active/roadmap")
    if m.get("host_absorption_terms"):
        reasons.append("host absorption risk")
    if m.get("loose"):
        reasons.append("loose cluster")
    if m.get("unstable"):
        reasons.append("unstable across seeds")
    if reasons:
        m["lane"] = "caution"
        m["lane_reasons"] = reasons
        if m.get("confidence") == "HIGH":
            m["confidence"] = "MEDIUM"
        return "caution"
    m["lane"] = "safe_entry"
    m["lane_reasons"] = []
    return "safe_entry"


def _niche_text(niche: Niche) -> str:
    top = sorted(niche.listings, key=lambda l: -l.demand)[:8]
    return " ".join(niche.keywords + [l.title for l in top]).lower()


def _has_word(hay: str, w: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", hay) is not None


_GENERIC_AUTHOR_WORDS = {"team", "plugin", "plugins", "wordpress", "the", "studio", "labs", "dev",
                         "developer", "developers", "software", "official", "inc", "llc", "ltd"}
