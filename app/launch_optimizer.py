"""Stage-3 Pre-Launch & Cold-Start Optimizer (v6.0).

Empirically audits a draft listing against ex-ante, Day-1 controllable levers measured
across 19,162 real marketplace indie newcomers (1,976 Atlassian Cloud + 17,186 WordPress),
and generates a Lead-User co-build + TOS-clean 3-review cold-start blueprint.

Strictly isolated from Stage-1 EV ranking and historical T3/T4/T5 validation.
"""
from __future__ import annotations

import glob
import gzip
import hashlib
import json
import os
import re
from collections import Counter
from typing import Optional

from . import buyer_intent, store

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")

_SUBTITLE_RE = re.compile(r"[:\-—–|]")
_STOP = {
    "for", "the", "and", "with", "your", "from", "into", "that", "this", "app", "apps",
    "plugin", "plugins", "cloud", "jira", "confluence", "atlassian", "wordpress", "apify",
    "tool", "tools", "actor", "scraper", "pro", "lite", "plus", "free", "best", "easy",
}

# In-process cache for lightweight category lookup (Atlassian 1.3MB loads in ~80ms)
_CAT_INDEX_CACHE: dict[str, dict] = {}

APIFY_CATEGORIES = [
    ("ECOMMERCE", ("shop", "store", "amazon", "shopify", "ebay", "price", "product", "review", "sku", "catalog")),
    ("LEAD_GENERATION", ("lead", "email", "contact", "b2b", "maps", "directory", "company", "apollo", "crm", "sales")),
    ("AI", ("ai", "llm", "rag", "markdown", "agent", "mcp", "transcript", "crawl", "vector", "chat")),
    ("SOCIAL_MEDIA", ("instagram", "tiktok", "twitter", "linkedin", "youtube", "reddit", "facebook", "social")),
    ("REAL_ESTATE", ("zillow", "property", "real estate", "rent", "house", "apartment", "listing", "mls")),
    ("JOBS", ("job", "jobs", "indeed", "glassdoor", "career", "hiring", "recruit", "salary")),
    ("TRAVEL", ("hotel", "flight", "airbnb", "booking", "travel", "trip", "restaurant")),
    ("NEWS", ("news", "article", "press", "rss", "blog", "media", "journal")),
    ("DEVELOPER_TOOLS", ("api", "github", "seo", "audit", "monitor", "webhook", "pdf", "screenshot", "html")),
    ("AUTOMATION", ("workflow", "sync", "automate", "schedule", "notify", "sheet", "export", "csv")),
]


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in _STOP}


def _latest_snapshot(pattern: str) -> Optional[str]:
    paths = sorted(glob.glob(os.path.join(DATA_DIR, pattern)))
    return paths[-1] if paths else None


def _get_atlassian_index() -> dict:
    if "atlassian" in _CAT_INDEX_CACHE:
        return _CAT_INDEX_CACHE["atlassian"]
    idx = {"by_title": {}, "by_key": {}, "apps": []}
    path = _latest_snapshot("atlassian_cloud_*.json.gz")
    if path and os.path.exists(path):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                raw = json.load(f)
            apps = raw["apps"] if isinstance(raw, dict) and "apps" in raw else raw
            for a in apps:
                cats = [c for c in (a.get("categories") or []) if isinstance(c, str) and c.strip()]
                if not cats:
                    continue
                title = (a.get("name") or "").strip()
                key = (a.get("key") or "").strip()
                inst = int(a.get("installs") or 0)
                if title:
                    idx["by_title"][title.lower()] = (cats, inst)
                if key:
                    idx["by_key"][key.lower()] = (cats, inst)
                idx["apps"].append((_tokens(f"{title} {a.get('tagLine') or ''}"), cats, inst))
        except Exception:
            pass
    _CAT_INDEX_CACHE["atlassian"] = idx
    return idx


def _get_wordpress_index() -> dict:
    if "wordpress" in _CAT_INDEX_CACHE:
        return _CAT_INDEX_CACHE["wordpress"]
    idx = {"by_title": {}, "by_slug": {}, "top_apps": []}
    path = _latest_snapshot("wp_directory_*.json.gz")
    if path and os.path.exists(path):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                raw = json.load(f)
            apps = raw["plugins"] if isinstance(raw, dict) and "plugins" in raw else raw
            for a in apps:
                raw_tags = a.get("tags") or []
                if isinstance(raw_tags, dict):
                    tags = [str(v).strip() for v in raw_tags.values() if str(v).strip()]
                elif isinstance(raw_tags, list):
                    tags = [str(v).strip() for v in raw_tags if str(v).strip()]
                else:
                    tags = []
                if not tags:
                    continue
                inst = int(a.get("active_installs") or a.get("installs") or 0)
                slug = (a.get("slug") or "").strip().lower()
                title = (a.get("name") or "").strip().lower()
                if slug:
                    idx["by_slug"][slug] = (tags, inst)
                if title:
                    idx["by_title"][title] = (tags, inst)
                if inst >= 1000:
                    idx["top_apps"].append((_tokens(f"{title} {' '.join(tags)}"), tags, inst))
        except Exception:
            pass
    _CAT_INDEX_CACHE["wordpress"] = idx
    return idx


def recommend_categories(niche: dict, platform: str) -> dict:
    """Find the exact 2–3 Marketplace categories (or 4–5 WP tags) where this niche's winners appear."""
    label = niche.get("label") or ""
    kws = niche.get("keywords") or [w.strip() for w in label.split("·") if w.strip()]
    kw_toks = _tokens(" ".join(kws) + " " + label)
    comps = niche.get("competitors") or []
    winners = ((niche.get("metrics") or {}).get("cohort") or {}).get("winners") or []

    scores: Counter[str] = Counter()
    winner_hits: Counter[str] = Counter()
    app_hits: Counter[str] = Counter()

    if platform == "atlassian":
        idx = _get_atlassian_index()
        # 1. Exact matches on this niche's actual incumbents + recent winners (highest weight)
        for c in comps:
            t = (c.get("title") or "").strip().lower()
            hit = idx["by_title"].get(t)
            if not hit and c.get("url"):
                m = re.search(r"/apps/\d+/([^/?#]+)", c["url"])
                if m:
                    hit = idx["by_key"].get(m.group(1).lower())
            if hit:
                cats, inst = hit
                w = 4 if inst >= 200 else 2
                for cat in cats:
                    scores[cat] += w
                    app_hits[cat] += 1
                    if inst >= 200:
                        winner_hits[cat] += 1
        for win in winners:
            t = (win.get("title") or "").strip().lower()
            hit = idx["by_title"].get(t)
            if hit:
                cats, _ = hit
                for cat in cats:
                    scores[cat] += 5
                    app_hits[cat] += 1
                    winner_hits[cat] += 1
        # 2. Keyword overlap across catalog if we have < 3 categories
        if len(scores) < 3 and kw_toks:
            for toks, cats, inst in idx["apps"]:
                ov = len(toks & kw_toks)
                if ov >= min(2, len(kw_toks)):
                    w = ov * (2 if inst >= 200 else 1)
                    for cat in cats:
                        scores[cat] += w
                        app_hits[cat] += 1
                        if inst >= 200:
                            winner_hits[cat] += 1

        recs = [
            {
                "name": cat,
                "score": int(sc),
                "app_hits": int(app_hits[cat]),
                "winner_hits": int(winner_hits[cat]),
            }
            for cat, sc in scores.most_common(4)
        ]
        return {
            "kind": "categories",
            "target_min": 2,
            "target_max": 3,
            "recommended": recs[:3],
            "backup": recs[3:4],
            "evidence_note": (
                "Measured on 1,976 Atlassian Cloud indie newcomers (90–730d): apps listed in 2–3 categories "
                "hit 200+ installs 3.47× more often (1.99× adjusted OR; 4.9× for 1-app indies), yet 81% pick only 1."
            ),
        }

    if platform == "wordpress":
        idx = _get_wordpress_index()
        for c in comps:
            t = (c.get("title") or "").strip().lower()
            hit = idx["by_title"].get(t)
            if not hit and c.get("url"):
                m = re.search(r"/plugins/([^/?#]+)", c["url"])
                if m:
                    hit = idx["by_slug"].get(m.group(1).lower())
            if hit:
                tags, inst = hit
                w = 4 if inst >= 1000 else 2
                for tag in tags:
                    tl = tag.lower()
                    scores[tl] += w
                    app_hits[tl] += 1
                    if inst >= 1000:
                        winner_hits[tl] += 1
        for win in winners:
            t = (win.get("title") or "").strip().lower()
            hit = idx["by_title"].get(t)
            if hit:
                tags, _ = hit
                for tag in tags:
                    tl = tag.lower()
                    scores[tl] += 5
                    app_hits[tl] += 1
                    winner_hits[tl] += 1
        if len(scores) < 5 and kw_toks:
            for toks, tags, inst in idx["top_apps"]:
                ov = len(toks & kw_toks)
                if ov >= min(2, len(kw_toks)):
                    for tag in tags:
                        tl = tag.lower()
                        scores[tl] += ov
                        app_hits[tl] += 1
                        winner_hits[tl] += 1
        # Always fall back cleanly to niche keywords if snapshot absent (e.g. unit tests)
        if not scores:
            for kw in kws[:5]:
                scores[kw.lower()] += 2
                app_hits[kw.lower()] += 1
        recs = [
            {
                "name": tag,
                "score": int(sc),
                "app_hits": int(app_hits[tag]),
                "winner_hits": int(winner_hits[tag]),
            }
            for tag, sc in scores.most_common(5)
        ]
        return {
            "kind": "tags",
            "target_min": 4,
            "target_max": 5,
            "recommended": recs,
            "backup": [],
            "evidence_note": (
                "Measured on 17,186 WordPress indie newcomers: plugins using 4–5 specific readme tags "
                "capture broader directory search surface (+24% breakout rate vs <4 tags). Use all 5 slots."
            ),
        }

    # Apify: fast taxonomy match (avoids loading 33MB gzip per request)
    hay = (label + " " + " ".join(kws) + " " + " ".join(c.get("title", "") for c in comps[:4])).lower()
    for cat_name, klist in APIFY_CATEGORIES:
        hits = sum(1 for k in klist if k in hay)
        if hits:
            scores[cat_name] += hits * 3
            app_hits[cat_name] += hits
    if not scores:
        scores["AUTOMATION"] = 2
        scores["DEVELOPER_TOOLS"] = 1
    recs = [
        {"name": cat, "score": int(sc), "app_hits": int(app_hits[cat]), "winner_hits": 0}
        for cat, sc in scores.most_common(3)
    ]
    return {
        "kind": "categories",
        "target_min": 2,
        "target_max": 3,
        "recommended": recs,
        "backup": [],
        "evidence_note": (
            "Apify Store search demotes new low-usage Actors in crowded legacy categories (Nov 2026 rule change). "
            "Pair 2–3 accurate non-saturated categories + explicit job keywords in the Actor title."
        ),
    }


def load_cached_deepdive(niche_label: str, platform: str, ttl_days: float = 30.0) -> Optional[dict]:
    """Read any already-cached Stage-2 deep-dive (JAC tickets, buyer queries) with zero HTTP calls."""
    ckey = "dd:" + platform + ":" + hashlib.sha256((niche_label or "").lower().encode()).hexdigest()[:16]
    try:
        cached = store.get_actor_meta([ckey], ttl_days=ttl_days).get(ckey)
        if cached and cached[0]:
            return json.loads(cached[0])
    except Exception:
        pass
    return None


def cold_start_blueprint(niche: dict, platform: str, deepdive: Optional[dict] = None) -> dict:
    """Build actionable Lead-User Co-Build outreach, TOS-clean 3-review prompt spec & 30-day cadence."""
    label = niche.get("label") or "this workflow"
    kws = niche.get("keywords") or [w.strip() for w in label.split("·") if w.strip()]
    primary_kw = kws[0] if kws else label
    comps = niche.get("competitors") or []
    leader = (comps[0].get("title") if comps else None) or ((niche.get("metrics") or {}).get("leader") or {}).get("title") or "the main incumbent"
    clean_leader = buyer_intent._clean_leader_name(leader) or leader
    un = niche.get("unmet_needs") or {}
    wa_quotes = (un.get("workarounds") or {}).get("quotes") or []
    top_theme = ((un.get("themes") or [{}])[0]).get("theme") or "slow / bloated setup"

    # Extract real Lead-User targets from cached Stage-2 deep-dive if available
    lead_targets: list[dict] = []
    open_queries: list[str] = []
    if deepdive:
        for q in (deepdive.get("queries") or []):
            if q.get("verdict") in ("OPEN WEDGE", "CAUTION"):
                open_queries.append(q["query"])
        pain = deepdive.get("pain") or {}
        for t in (pain.get("jac_tickets") or [])[:4]:
            lead_targets.append({
                "source": "Atlassian JAC",
                "title": f"{t.get('key', '')}: {t.get('summary', '')}".strip(": "),
                "signal": f"{t.get('votes', 0)} admin votes · {t.get('status', 'Open')}",
                "url": t.get("url") or "",
            })
        for th in (pain.get("forum_threads") or [])[:4]:
            lead_targets.append({
                "source": "WP Support Forum",
                "title": th.get("title") or "",
                "signal": "workaround thread" if th.get("workaround") else "active pain thread",
                "url": th.get("url") or "",
            })
        for gh in (pain.get("github_issues") or [])[:3]:
            lead_targets.append({
                "source": "GitHub Issue",
                "title": gh.get("title") or "",
                "signal": f"{gh.get('comments', 0)} comments · {gh.get('repo', '')}",
                "url": gh.get("url") or "",
            })

    def _clean_hook(raw_s: str, max_len: int = 84) -> str:
        s = re.sub(r"^\d\s*★\s*review\s*[—–\-:]\s*", "", (raw_s or "").strip(), flags=re.I)
        s = re.sub(r"\s+", " ", s).strip(" \"'.,;:")
        if len(s) > max_len:
            s = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
        return s

    hook_ref = (
        _clean_hook(lead_targets[0]["title"], 90)
        if lead_targets
        else (
            _clean_hook(wa_quotes[0], 84)
            if wa_quotes and len(_clean_hook(wa_quotes[0], 84)) >= 20
            else f"the {top_theme} workaround around {clean_leader}"
        )
    )
    platform_noun = {"atlassian": "Atlassian Forge app", "wordpress": "WordPress plugin", "apify": "Apify Actor"}.get(platform, "tool")
    outreach_template = (
        f"Hi [Name] — I saw your note about \"{hook_ref}\". "
        f"I built a tiny 1-click {platform_noun} that fixes just that exact {primary_kw} pain (free starter tier, zero bloat — 30-sec GIF: [link]). "
        f"Would you be open to trying it on a test workspace and telling me what's still missing or broken?"
    )

    if platform == "atlassian":
        cliff_stat = "1.1% (<3 reviews) → 23.9% (≥3 reviews) on 1,976 Atlassian indie newcomers (bidirectional — winners get reviews AND early reviews lift conversion)."
        prompt_trigger = (
            "In Forge UI: track core_action_ok in Forge Storage per user. After 3 successful runs across ≥2 separate days, "
            "show a single subtle inline card: 'Saved you time? An honest review on Marketplace helps a solo dev keep this free tier alive' "
            "+ 'Report a bug directly'. Permanent dismiss on click; zero incentives; zero rating-gating."
        )
    elif platform == "wordpress":
        cliff_stat = "0.55% (<3 reviews) → 12.53% (≥3 reviews) on 17,186 WordPress indie newcomers (bidirectional — causally nudgeable via timing)."
        prompt_trigger = (
            "In WP Admin: store activation date + successful_jobs in wp_options. After ≥7 days AND ≥3 completed jobs, "
            "show one dismissable admin notice linking to wordpress.org/support/plugin/<slug>/reviews/#new-post + a direct support link. "
            "Never gate by stars, never offer discounts for reviews, dismiss permanently on click."
        )
    else:
        cliff_stat = "Early ratings + high run success rate govern Apify Store trust and search conversion."
        prompt_trigger = (
            "In Actor output summary / README: log clean run stats (items extracted, cost, zero-error check) and include a subtle "
            "'Found this useful? Leave an honest review or open an issue for a 24h fix' line after successful runs."
        )

    return {
        "lead_user_method": {
            "science": "MIT Lead-User Method (von Hippel, Management Science 1986–2002)",
            "goal": "Recruit 3–5 Lead Users already hacking workarounds BEFORE broad launch so Day 1 starts with pull, not silence.",
            "targets": lead_targets[:5],
            "has_live_threads": bool(lead_targets),
            "fallback_hint": (
                None if lead_targets
                else "Click 'Buyer-intent & 3 wedges' on this card first to auto-populate real live JAC tickets / forum workaround threads here."
            ),
            "outreach_template": outreach_template,
            "open_queries": open_queries[:4],
        },
        "review_cliff_spec": {
            "science": "Cold-Start Social Proof (Chevalier & Mayzlin 2006; Steam 2019 in-app prompt RCT: 4.1× review lift, arXiv:2611.02623v1)",
            "measured_cliff": cliff_stat,
            "honesty_note": "Never buy or gate reviews (violates Marketplace TOS). Aim for 3–5 genuine Lead-User + Happy-Moment reviews in Weeks 1–3.",
            "trigger_spec": prompt_trigger,
            "reply_rule": "Reply to EVERY review & support ticket within 24h (Hassan et al. 2018: developer replies raise rating-upgrade odds ~6×).",
        },
        "cadence_30d": [
            "Week 1: Ship v1 to 3–5 Lead Users; push v1.0.1 within 48h fixing their #1 friction point.",
            "Week 2: Publish 30-sec animated GIF + exact buyer-query terms on listing page; verify 2–3 categories/tags are indexed.",
            "Week 4: Ship v1.1.0 addressing top support request (apps updated ≤90d correlate 5.57× with breakout — mixed freshness ASO + live traction).",
        ],
    }


def audit_listing(
    niche: dict,
    platform: str,
    *,
    app_name: str,
    tagline: str = "",
    categories: Optional[list[str]] = None,
    pricing_mode: str = "free_beachhead",
    has_beachhead: bool = False,
) -> dict:
    """Score a pre-launch draft listing on strictly ex-ante, Day-1 controllable levers."""
    from .pipeline import positioning_score

    name = re.sub(r"\s+", " ", (app_name or "").strip())
    tag = re.sub(r"\s+", " ", (tagline or "").strip())
    if len(name) < 3:
        raise ValueError("Enter a draft App Name (at least 3 characters).")
    if pricing_mode not in ("free_beachhead", "freemium_10_free", "paid_only"):
        pricing_mode = "free_beachhead"

    rec_cat = recommend_categories(niche, platform)
    deepdive = load_cached_deepdive(niche.get("label") or "", platform)
    chosen = [c.strip() for c in (categories or []) if isinstance(c, str) and c.strip()]
    rec_names_l = {r["name"].lower() for r in rec_cat["recommended"]}

    checks: list[dict] = []
    score = 0

    # 1. Discovery Surface (Categories / Tags) — 25 pts (Strictly Ex-Ante)
    tmin, tmax = rec_cat["target_min"], rec_cat["target_max"]
    n_chosen = len(chosen)
    matched_rec = sum(1 for c in chosen if c.lower() in rec_names_l)
    if n_chosen >= tmin:
        pts = 25 if (matched_rec >= 1 or not rec_names_l) else 20
        score += pts
        checks.append({
            "id": "surface",
            "label": f"Discovery surface ({n_chosen} {rec_cat['kind']})",
            "status": "pass",
            "points": pts,
            "max_points": 25,
            "causal_tag": "ex-ante controllable",
            "detail": (
                f"Covers {n_chosen} {rec_cat['kind']} (target {tmin}–{tmax}). "
                + (f"Matches {matched_rec} top winner shelf(s)." if matched_rec else "Consider swapping in 1–2 recommended winner shelves below.")
            ),
        })
    else:
        pts = 8 if n_chosen == 1 else 0
        score += pts
        checks.append({
            "id": "surface",
            "label": f"Discovery surface ({n_chosen} {rec_cat['kind']})",
            "status": "fail" if n_chosen == 0 else "warn",
            "points": pts,
            "max_points": 25,
            "causal_tag": "ex-ante controllable",
            "detail": (
                f"Only {n_chosen} selected (target {tmin}–{tmax}). On Atlassian, single-category indies lose ~2×–4.9× discovery odds vs 2–3 categories. "
                f"Click recommended chips to add shelves."
            ),
        })

    # 2. Title Subtitle Architecture (— / : / |) — 20 pts (Strictly Ex-Ante)
    has_sub = bool(_SUBTITLE_RE.search(name))
    sub_parts = [p.strip() for p in _SUBTITLE_RE.split(name, maxsplit=1)] if has_sub else [name]
    concise = len(name) <= 65
    if has_sub and len(sub_parts) == 2 and len(sub_parts[0]) >= 3 and len(sub_parts[1]) >= 8 and concise:
        pts = 20
        score += pts
        checks.append({
            "id": "subtitle",
            "label": "Title + Job Subtitle (— / : / |)",
            "status": "pass",
            "points": pts,
            "max_points": 20,
            "causal_tag": "ex-ante controllable",
            "detail": f"Clean Brand + Job-to-be-done structure ({len(name)} chars). Adjusted OR: 2.22× on Atlassian, 1.59× on WordPress.",
        })
    elif has_sub and not concise:
        pts = 12
        score += pts
        checks.append({
            "id": "subtitle",
            "label": "Title + Job Subtitle (too long)",
            "status": "warn",
            "points": pts,
            "max_points": 20,
            "causal_tag": "ex-ante controllable",
            "detail": f"Has subtitle delimiter but {len(name)} chars may truncate in search cards — tighten to ≤65 chars.",
        })
    else:
        pts = 5
        score += pts
        checks.append({
            "id": "subtitle",
            "label": "Missing Job-to-be-Done Subtitle",
            "status": "warn",
            "points": pts,
            "max_points": 20,
            "causal_tag": "ex-ante controllable",
            "detail": "Use 'BrandName — Exact Job Description' (e.g. 'SprintCap — Jira Sprint Capacity Planner'). Measured lift: 2.22× adj OR (Atlassian), 1.59× (WP).",
        })

    # 3. Tagline Specificity & Buyer-Query Fit — 15 pts (Strictly Ex-Ante)
    draft_full = f"{name} {tag}".strip()
    trap, trap_hits = buyer_intent.is_free_info_trap(tag)
    niche_toks = _tokens((niche.get("label") or "") + " " + " ".join(niche.get("keywords") or []))
    draft_toks = _tokens(draft_full)
    kw_overlap = len(niche_toks & draft_toks)
    if len(tag) >= 80 and kw_overlap >= 1 and not trap:
        pts = 15
        score += pts
        checks.append({
            "id": "tagline",
            "label": f"Specific tagline ({len(tag)} chars)",
            "status": "pass",
            "points": pts,
            "max_points": 15,
            "causal_tag": "ex-ante controllable",
            "detail": f"≥80 chars with concrete niche buyer terms (1.81×–2.19× adj OR on Atlassian) and zero Free-Info Trap fluff.",
        })
    elif trap:
        pts = 4
        score += pts
        checks.append({
            "id": "tagline",
            "label": "Tagline contains Free-Info Trap words",
            "status": "warn",
            "points": pts,
            "max_points": 15,
            "causal_tag": "ex-ante controllable",
            "detail": f"Matched non-commercial terms ({', '.join(trap_hits)}). Replace with buyer action/outcome copy (≥80 chars).",
        })
    else:
        pts = 7 if len(tag) >= 40 else 2
        score += pts
        checks.append({
            "id": "tagline",
            "label": f"Tagline too short ({len(tag)} chars)" if len(tag) < 80 else "Tagline misses niche keywords",
            "status": "warn",
            "points": pts,
            "max_points": 15,
            "causal_tag": "ex-ante controllable",
            "detail": "Aim for 80–160 chars spelling out the exact workflow fixed, who it's for, and the measurable time/cost saved.",
        })

    # 4. Zero-Friction Entry Pricing (Zero-Price Effect + Beachhead Status) — 25 pts (Strictly Ex-Ante)
    m = niche.get("metrics") or {}
    corridor = ""
    if m.get("price_min_25u") and m.get("price_max_25u"):
        corridor = f" Niche 25-seat corridor: ${m['price_min_25u']:.0f}–${m['price_max_25u']:.0f}/mo."
    elif m.get("measured_price_25u"):
        corridor = f" Niche median 25-seat price: ${m['measured_price_25u']:.0f}/mo."

    if pricing_mode in ("free_beachhead", "freemium_10_free"):
        pts = 25
        score += pts
        mode_lbl = "100% Free Beachhead" if pricing_mode == "free_beachhead" else "Freemium (Free ≤10 users)"
        checks.append({
            "id": "pricing",
            "label": f"Zero-friction entry ({mode_lbl})",
            "status": "pass",
            "points": pts,
            "max_points": 25,
            "causal_tag": "ex-ante controllable",
            "detail": (
                f"Removes B2B procurement friction (Zero-Price Effect: 2.15× adj OR overall; 4.0×–4.6× for 1-app Atlassian indies).{corridor}"
            ),
        })
    elif has_beachhead:
        pts = 20
        score += pts
        checks.append({
            "id": "pricing",
            "label": "Paid-only (backed by existing Beachhead)",
            "status": "pass",
            "points": pts,
            "max_points": 25,
            "causal_tag": "ex-ante controllable",
            "detail": (
                f"Acceptable because you already have an installed Beachhead to cross-promote from (vendors with 1 app ≥200 installs hit 17.65% vs 0.69%).{corridor}"
            ),
        })
    else:
        pts = 5
        score += pts
        checks.append({
            "id": "pricing",
            "label": "High-friction Paid-only on Shot #1 (0 beachheads)",
            "status": "fail",
            "points": pts,
            "max_points": 25,
            "causal_tag": "ex-ante controllable",
            "detail": (
                f"Pure 1-app indies launching Paid-only hit 200+ installs only 0.25% of the time (1/408) vs 1.01%–3.37% Free-to-start. "
                f"Switch Shot #1 to a Free Beachhead or 10-user-free tier to build your base first.{corridor}"
            ),
        })

    # 5. Rule 29 Optimal Distinctiveness (SMJ 2019) — 15 pts
    pos = positioning_score(niche, draft_full)
    if pos["sim_top"] >= 0.15 and pos["distinctiveness"] >= 0.05:
        pts = 15
        pstat = "pass"
    elif pos["sim_top"] >= 0.08 and pos["distinctiveness"] >= 0.0:
        pts = 11
        pstat = "pass"
    else:
        pts = 5
        pstat = "warn"
    score += pts
    checks.append({
        "id": "distinctiveness",
        "label": "Rule 29 Optimal Distinctiveness",
        "status": pstat,
        "points": pts,
        "max_points": 15,
        "causal_tag": "ex-ante copy signal",
        "detail": (
            f"Top winners {pos['sim_top']*100:.0f}% · typical {pos['sim_typical']*100:.0f}% · "
            f"net {pos['distinctiveness']*100:+.0f}%. {pos['verdict']}"
        ),
    })

    verdict = "READY TO SHIP" if score >= 80 else ("TUNE BEFORE LAUNCH" if score >= 55 else "FIX HIGH-LEVERAGE GAPS")
    return {
        "niche_label": niche.get("label") or "",
        "platform": platform,
        "score": int(score),
        "max_score": 100,
        "verdict": verdict,
        "checks": checks,
        "positioning": pos,
        "categories": rec_cat,
        "blueprint": cold_start_blueprint(niche, platform, deepdive),
        "honesty_note": (
            "This score audits ONLY strictly ex-ante, Day-1 controllable levers (categories, subtitle, tagline, zero-friction entry, distinctiveness). "
            "Crossing the 3-review cliff and maintaining 30-day updates happen post-launch and are tracked in the blueprint below — never baked into fake probability multipliers."
        ),
    }
