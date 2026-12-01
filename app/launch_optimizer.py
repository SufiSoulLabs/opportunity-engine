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

    if platform == "hubspot":
        hs_cats = [
            ("Workflow Automation", ("workflow", "automate", "automation", "sync", "trigger", "action", "routing", "round robin")),
            ("Data Management", ("data", "dedupe", "duplicate", "clean", "import", "export", "sheets", "airtable", "enrich", "property")),
            ("Sales Enablement", ("sales", "deal", "pipeline", "quote", "proposal", "esign", "signature", "contract", "sequence", "linkedin")),
            ("Calling & Messaging", ("sms", "whatsapp", "call", "calling", "phone", "dialer", "slack", "teams", "chat")),
            ("Analytics & Data", ("analytics", "report", "reporting", "dashboard", "attribution", "utm", "bi", "metrics")),
            ("Lead Generation", ("lead", "form", "forms", "popup", "webinar", "event", "landing", "booking", "calendar", "meeting")),
            ("Finance & Accounting", ("invoice", "billing", "stripe", "quickbooks", "xero", "accounting", "payment", "subscription")),
            ("Customer Service", ("ticket", "support", "helpdesk", "portal", "onboarding", "nps", "survey", "zendesk", "intercom")),
        ]
        hay = (label + " " + " ".join(kws) + " " + " ".join(c.get("title", "") for c in comps[:4])).lower()
        for cat_name, klist in hs_cats:
            hits = sum(1 for k in klist if k in hay)
            if hits:
                scores[cat_name] += hits * 3
                app_hits[cat_name] += hits
        if len(scores) < 2:
            scores["Workflow Automation"] += 2
            scores["Data Management"] += 1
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
                "HubSpot App Marketplace has only ~2,778 apps serving 300k paying B2B firms (10× less flooded than Shopify). "
                "Pick 2–3 accurate categories + explicit CRM Card / Workflow Action keywords in your listing."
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


_MULTIPLAYER_ATL_RE = re.compile(
    r"\b(poker|diagram|chart|whiteboard|roadmap|gantt|timeline|calendar|retrospective|board|dashboard|gadget|form|portal|template|macro|table|checklist|approval|poll|vote|embed|share|export|pdf|slack|teams|capacity|planning|sprint)\b",
    re.I,
)
_ADMIN_ONLY_ATL_RE = re.compile(
    r"\b(audit|backup|migration|cleanup|permission|permissions|bulk|script|sso|ldap|archive|compliance|license|health|log|logs|webhook|api)\b",
    re.I,
)


def strategic_moat_signals(niche: dict, platform: str) -> dict:
    """Compute Game Theory (Judo Shield) & Epidemiology (Team-Visible R0) diagnostics.

    Strictly diagnostic — zero effect on frozen Stage-1 EV or historical T3/T4/T5.
    """
    m = niche.get("metrics") or {}
    label = niche.get("label") or ""
    kws = " ".join(niche.get("keywords") or [])
    comps = niche.get("competitors") or []
    leader = m.get("leader") or (comps[0] if comps else {}) or {}
    leader_dem = int(leader.get("demand") or (comps[0].get("demand") if comps else 0) or 0)
    price_25 = float(m.get("measured_price_25u") or 0.0)
    gen_share = float(m.get("generalist_share") or 0.0)

    # 1. Game Theory — Judo Economics / Incumbent Cannibalization Shield (Gelman & Salop 1983)
    giant_cut = 5000 if platform == "atlassian" else (50000 if platform == "wordpress" else 5000)
    mid_cut = 1500 if platform == "atlassian" else (10000 if platform == "wordpress" else 1500)
    is_giant = leader_dem >= giant_cut
    is_mega = leader_dem >= giant_cut * 2
    high_price = price_25 >= 75.0
    bloated = gen_share >= 0.33

    if is_mega or (is_giant and (high_price or bloated or platform != "atlassian")):
        judo_tier = "HIGH"
        judo_note = (
            f"Giant leader ({leader_dem:,} installs"
            + (f", ~${price_25:.0f}/mo at 25 seats" if price_25 else "")
            + ") cannot cut price or unbundle a lightweight wedge without cannibalizing enterprise ARR. "
            "Measured on Atlassian: newcomers win 1.97× more often against ≥5k-install leaders (5.83% vs 2.96%)."
        )
    elif is_giant or (leader_dem >= mid_cut and (high_price or bloated)):
        judo_tier = "MODERATE"
        judo_note = (
            f"Established leader ({leader_dem:,} installs) gives partial cannibalization cover — "
            "stay specialized on 1 unbundled workflow so you don't trigger a head-on feature war."
        )
    else:
        judo_tier = "LOW"
        judo_note = (
            f"Smaller/hungry leader ({leader_dem:,} installs) has less to lose and can copy fast — "
            "rely on Lead-User speed and persona cross-promotion rather than incumbent inertia."
        )

    # 2. Epidemiology — Intra-Org Team Visibility (R0 > 0)
    hay = f"{label} {kws} " + " ".join((c.get("title") or "") for c in comps[:3])
    is_mp = bool(_MULTIPLAYER_ATL_RE.search(hay))
    is_adm = bool(_ADMIN_ONLY_ATL_RE.search(hay))
    if platform == "atlassian":
        if is_mp and not is_adm:
            vis_tier = "TEAM-VISIBLE"
            vis_note = (
                "Whole team sees & touches this workflow daily (intra-org R0 > 0). "
                "Measured on 1,976 Atlassian indie newcomers: multi-player apps break out 2.77× more often at 200+ installs (4.93% vs 1.78%)."
            )
        elif is_adm and not is_mp:
            vis_tier = "ADMIN-ONLY"
            vis_note = (
                "Single-player back-office utility (only 1 admin sees it; R0 ≈ 0). "
                "Breaks out less often organically (1.78% vs 4.93%) — pair with strong JAC Lead-User outreach & multi-category shelves."
            )
        else:
            vis_tier = "MIXED"
            vis_note = "Hybrid admin + team exposure — add a shareable board/export/card artifact so teammates see the tool naturally."
    elif platform == "hubspot":
        vis_tier = "TEAM-VISIBLE" if (is_mp or any(k in hay for k in ("deal", "sales", "crm", "contact", "pipeline", "whatsapp", "meeting", "quote"))) else "MIXED"
        vis_note = (
            "CRM Cards & Deal/Contact sidebar widgets are seen daily by every rep in HubSpot (intra-org R0 > 0) — "
            "pair with RevOps agency templates for warm multi-account rollouts."
        )
    elif platform == "wordpress":
        vis_tier = "WP-POLICY-CAP"
        vis_note = (
            "WordPress.org bans forced 'Powered by' backlinks in free plugins — our 17,186-plugin check confirmed public widgets "
            "show no viral lift over admin plugins (1.16% vs 1.31%). Win via search tags, reviews, and suite cross-promo instead."
        )
    else:
        vis_tier = "MIXED"
        vis_note = "Apify discovery is API/workflow driven — embed shareable Make/n8n/MCP templates to generate organic referral loops."

    return {
        "judo_shield": {"tier": judo_tier, "leader_demand": leader_dem, "note": judo_note},
        "team_visibility": {"tier": vis_tier, "note": vis_note},
    }


def _activation_and_pricing_blueprint(niche: dict, platform: str) -> dict:
    """Cognitive Psychology (Endowed Progress) + Survival Analysis + Mechanism Design Pricing."""
    label = niche.get("label") or "this workflow"
    kws = niche.get("keywords") or [w.strip() for w in label.split("·") if w.strip()]
    primary_kw = kws[0] if kws else label
    m = niche.get("metrics") or {}
    p_med = float(m.get("measured_price_25u") or 0.0)
    p_min = float(m.get("price_min_25u") or 0.0)
    p_max = float(m.get("price_max_25u") or 0.0)

    if p_med > 0:
        anchor_paid = max(15, int(round(p_med * 0.45 / 5.0) * 5))
        annual_mo = max(12, int(round(anchor_paid * 0.83)))
        corridor_txt = (
            f"Incumbents charge ${p_min:.0f}–${p_max:.0f}/mo (median ${p_med:.0f}/mo for 25 seats)."
            if p_max > p_min and p_min > 0
            else f"Incumbent median is ~${p_med:.0f}/mo for 25 seats."
        )
        paid_tier = f"${anchor_paid}/mo (~${annual_mo}/mo billed annually — 2 months free default) for 25-seat teams (~45% of incumbent median)."
    else:
        corridor_txt = "No live 25-seat price corridor measured yet — anchor below top incumbent's Pro tier."
        paid_tier = "$29–$49/mo predictable flat tier (annual default: 2 months free; bill via Paddle / Dodo Payments MoR) once your Free Beachhead crosses 100+ installs."

    if platform == "atlassian":
        gate = "Free up to 10 Jira users (or 1 active board); paid tier unlocks >10 users, multi-board rollups & CSV/PDF export."
        step2 = f"Auto-read the user's current Jira sprint/project on first open (ZERO blank screen — render real {primary_kw} data in <10 seconds)."
    elif platform == "hubspot":
        gate = "Free starter tier (up to 100 records/mo or 1 workflow); paid tier via Paddle/Dodo Payments unlocks unlimited records, multi-pipeline sync & agency multi-portal billing."
        step2 = f"Auto-connect via 1-click OAuth and render real {primary_kw} insight right inside the HubSpot CRM Card in <30 seconds (ZERO blank screen)."
    elif platform == "wordpress":
        gate = "100% Free core plugin on WP.org; Pro unlocks automation rules, multi-site/agency presets, or scheduled exports."
        step2 = f"Pre-load 1 working {primary_kw} preset on activation so the user sees a live preview in <60 seconds without reading docs."
    else:
        gate = "Generous free monthly runs + clean JSON/CSV schema; paid flat monthly rental unlocks scheduled runs & webhooks."
        step2 = f"Include a 1-click pre-filled sample input so first-time users see clean {primary_kw} output in <30 seconds."

    return {
        "day1_activation": {
            "science": "Endowed Progress Effect (Nunes & Drèze 2006, JCR: 19% → 34% completion) + Weibull Infant-Mortality Hazard",
            "why": "60%–80% of B2B installs churn in Days 1–7 from blank-screen cognitive load. Doubling Day-1 activation doubles LTV with zero extra traffic.",
            "ttfv_target": "< 2 minutes to first completed job",
            "endowed_checklist": [
                "Step 1 of 3 [PRE-CHECKED · 33% done]: Connected to your workspace automatically.",
                f"Step 2 of 3: {step2}",
                f"Step 3 of 3: Complete 1 real {primary_kw} action & save/share with 1 teammate (triggers activation event).",
            ],
        },
        "pricing_architecture": {
            "science": "Mechanism Design — Zero-Price Effect (Shampanier/Ariely 2007) + Incumbent Price Anchoring",
            "corridor": corridor_txt,
            "free_tier": "Shot #1 Beachhead: 100% Free or Free ≤10 seats to eliminate procurement friction.",
            "paid_anchor": paid_tier,
            "upgrade_gate": gate,
        },
    }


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
    platform_noun = {
        "atlassian": "Atlassian Forge app",
        "hubspot": "HubSpot CRM Card / Workflow app",
        "wordpress": "WordPress plugin",
        "apify": "Apify Actor",
    }.get(platform, "tool")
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
    elif platform == "hubspot":
        cliff_stat = "On HubSpot's ~2,778-app store, crossing 3–5 verified customer reviews separates trusted RevOps picks from unknown listings."
        prompt_trigger = (
            "In HubSpot App Settings / CRM Card: after 3 successful workflow runs across ≥2 days, show one subtle dismissable banner: "
            "'Saving your RevOps team time? Leave an honest review on HubSpot Marketplace or email the founder directly for a 24h fix.' "
            "Zero incentives; zero rating-gating."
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

    # v8.0 Paid-First Reverse-SaaS & Boutique Partner Co-Sell Kit (Tweak #1 + Tweak #2)
    m = niche.get("metrics") or {}
    p_med = float(m.get("measured_price_25u") or 60.0)
    fixed_fee = 750 if p_med >= 60 else 500
    partner_meta = {
        "atlassian": ("Silver/Gold Atlassian Solution Partners (3–25 person Jira agencies)", "https://partnerdirectory.atlassian.com/"),
        "hubspot": ("Boutique HubSpot RevOps & Solutions Partners", "https://ecosystem.hubspot.com/marketplace/solutions"),
        "wordpress": ("WordPress / WooCommerce Maintenance Agencies", "https://jobs.wordpress.net/"),
        "apify": ("B2B Automation / Clay / Make / n8n Agencies", "https://community.apify.com/"),
    }.get(platform, ("Boutique Implementation Agencies", ""))
    plat_display = {"atlassian": "Atlassian", "hubspot": "HubSpot", "wordpress": "WordPress", "apify": "Apify"}.get(platform, platform.title())
    reverse_saas_kit = {
        "odds_note": "Flips cold ~12% store speculation into ~65–80% 90-day cash odds: get paid $500–$1.5k to build v1 for Client #1, retain generic IP, then publish warm with 3 real reviews.",
        "fixed_fee_usd": fixed_fee,
        "client_pitch": (
            f"Hi [Name] — saw your post about {primary_kw} in {plat_display}. "
            f"I build lightweight custom {platform_noun}s and can ship a working fix tailored to your workspace in 48 hours for a flat ${fixed_fee} "
            f"(100% refundable if it doesn't solve the workflow). Because I'd like to keep rights to publish a generic version later, "
            f"you also get a free lifetime license and priority fixes. Want a quick 30-second mockup of how it'd look?"
        ),
        "ip_clause": (
            "IP & Lifetime License Clause: Client receives a perpetual, royalty-free internal license for the delivered tool plus 60 days of priority bugfixes. "
            "Developer retains ownership of the underlying generic codebase (excluding any Client confidential data, branding, or business logic) "
            "and may package and distribute a generalized version on public app marketplaces."
        ),
        "partner_target": partner_meta[0],
        "partner_directory_url": partner_meta[1],
        "partner_pitch": (
            f"Hi [Founder] — I specialize in building fast, focused {platform_noun}s (currently focused on {label} where bloated suites like {clean_leader} frustrate small teams). "
            f"If your clients ever ask for a lightweight {primary_kw} utility that native tools don't cover, I'd love to be your 48-hour micro-app concierge: "
            f"your agency gets free unlimited NFR/demo licenses, 25% referral rev-share on paid installs, and 48h turnaround so you look like a hero. "
            f"Open to seeing a 30-second GIF of what I just built?"
        ),
    }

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
        "reverse_saas_and_partner": reverse_saas_kit,
        "review_cliff_spec": {
            "science": "Cold-Start Social Proof (Chevalier & Mayzlin 2006; Steam 2019 in-app prompt RCT: 4.1× review lift, arXiv:2611.02623v1)",
            "measured_cliff": cliff_stat,
            "honesty_note": "Never buy or gate reviews (violates Marketplace TOS). Aim for 3–5 genuine Lead-User + Happy-Moment reviews in Weeks 1–3.",
            "trigger_spec": prompt_trigger,
            "reply_rule": "Reply to EVERY review & support ticket within 24h (Hassan et al. 2018: developer replies raise rating-upgrade odds ~6×).",
        },
        "activation_and_pricing": _activation_and_pricing_blueprint(niche, platform),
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
        "moat_signals": strategic_moat_signals(niche, platform),
        "blueprint": cold_start_blueprint(niche, platform, deepdive),
        "honesty_note": (
            "This score audits ONLY strictly ex-ante, Day-1 controllable levers (categories, subtitle, tagline, zero-friction entry, distinctiveness). "
            "Crossing the 3-review cliff and maintaining 30-day updates happen post-launch and are tracked in the blueprint below — never baked into fake probability multipliers."
        ),
    }
