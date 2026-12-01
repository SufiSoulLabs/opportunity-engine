"""Stage-2 live buyer-intent query discovery, supply gate, pain-thread mining & 3-wedge compressor.

Strictly on-demand (/api/deepdive and /api/query-audit) — NEVER called inside ev.simulate()
or historical T3 time-machine backtests, guaranteeing zero look-ahead leakage.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import httpx

from . import store

UA = {"User-Agent": "OpportunityEngine/5.4 (+https://localhost)"}

# Deterministic Free-Info Trap terms: high search volume, terrible monetization.
FREE_INFO_PATTERNS = [
    r"\bfree\b",
    r"\bopen[\s-]?source\b",
    r"\btutorials?\b",
    r"\bhow\s+to\b",
    r"\bwhat\s+(is|are)\b",
    r"\bguides?\b",
    r"\bexamples?\b",
    r"\bsamples?\b",
    r"\bcourses?\b",
    r"\bcheat\s*sheet\b",
    r"\bpdf\s+download\b",
    r"\bdefinition\b",
    r"\bgithub\b",
    r"\btemplates?\s+free\b",
]
_FREE_INFO_RE = [(p, re.compile(p, re.I)) for p in FREE_INFO_PATTERNS]

_SWITCHING_RE = re.compile(
    r"\b(alternative|alternatives|replace|replacement|instead\s+of|without|vs\.?|cheaper|migrate\s+from|switch\s+from)\b",
    re.I,
)
_COMMERCIAL_RE = re.compile(
    r"\b(app|apps|plugin|plugins|addon|add-on|tool|tools|software|planner|tracker|manager|integration|sync|scraper|extractor|api|pricing|paid|pro|forge|cloud)\b",
    re.I,
)
_WORKAROUND_THREAD_RE = re.compile(
    r"\b(workaround|spreadsheet|google\s+sheets?|excel|csv|manually|manual|alternative|replace|too\s+expensive|broken|missing)\b",
    re.I,
)

# Strip marketing fluff from incumbent titles before building "{leader} alternative" queries
_TITLE_NOISE = re.compile(
    r"\s*[-–—:|(].*$|\b(for\s+jira|for\s+confluence|cloud|by\s+\w+|app|plugin|pro|lite|plus|enterprise|ultimate)\b",
    re.I,
)


def is_free_info_trap(query: str) -> tuple[bool, list[str]]:
    """Return (is_trap, matched_terms) for non-commercial / free-info search intent."""
    q = (query or "").strip()
    hits = []
    for _, rx in _FREE_INFO_RE:
        m = rx.search(q)
        if m:
            hits.append(m.group(0).lower())
    return (len(hits) > 0, sorted(set(hits)))


def classify_intent(query: str) -> tuple[str, list[str]]:
    """Classify a buyer query into free_info_trap | switching | commercial | problem."""
    trap, hits = is_free_info_trap(query)
    if trap:
        return "free_info_trap", hits
    if _SWITCHING_RE.search(query):
        return "switching", []
    if _COMMERCIAL_RE.search(query):
        return "commercial", []
    return "problem", []


def _clean_leader_name(title: str) -> str:
    t = _TITLE_NOISE.sub(" ", title or "").strip()
    t = re.sub(r"\s+", " ", t)
    words = t.split()[:3]
    out = " ".join(words).strip()
    return out if len(out) >= 3 else ""


def _query_tokens(q: str) -> set[str]:
    stop = {"jira", "confluence", "atlassian", "wordpress", "wp", "apify", "plugin", "plugins",
            "app", "apps", "addon", "cloud", "for", "the", "and", "with", "without", "to", "in",
            "of", "a", "an", "best", "top", "alternative", "alternatives", "tool", "tools", "scraper", "api"}
    toks = {w for w in re.findall(r"[a-z0-9]+", (q or "").lower()) if len(w) >= 3 and w not in stop}
    return toks


def _is_exact_title_match(query: str, title: str) -> bool:
    """True when the listing title contains the core non-generic query terms."""
    qtoks = _query_tokens(query)
    if not qtoks:
        return False
    tl = (title or "").lower()
    if query.lower().strip() in tl:
        return True
    ttoks = set(re.findall(r"[a-z0-9]+", tl))
    overlap = len(qtoks & ttoks) / len(qtoks)
    return overlap >= 0.8


async def _google_suggest(client: httpx.AsyncClient, seed: str) -> list[str]:
    url = "https://suggestqueries.google.com/complete/search?client=firefox&q=" + urllib.parse.quote(seed)
    try:
        r = await client.get(url, headers=UA, timeout=5.0)
        if r.status_code != 200:
            return []
        data = r.json()
        if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], list):
            return [str(x).strip() for x in data[1] if isinstance(x, str) and x.strip()]
    except Exception:
        pass
    return []


async def expand_buyer_queries(seed: str, platform: str, leader_titles: list[str] | None = None,
                               limit: int = 8) -> list[dict]:
    """Expand a niche or seed phrase into live commercial, switching, and problem queries."""
    clean_seed = re.sub(r"\s+", " ", (seed or "").replace("·", " ")).strip()
    if not clean_seed:
        return []
    # Strip existing platform words so we never emit "jira jira ..." or "... for jira" twice
    base_seed = re.sub(r"\b(jira|confluence|atlassian|wordpress|wp|apify|hubspot|for\s+jira|for\s+confluence|for\s+hubspot)\b", " ", clean_seed, flags=re.I)
    base_seed = re.sub(r"\s+", " ", base_seed).strip() or clean_seed
    leaders = [_clean_leader_name(t) for t in (leader_titles or [])[:3]]
    leaders = [l for l in leaders if l]

    if platform == "atlassian":
        seeds = [f"jira {base_seed} ", f"jira {base_seed} app ", f"jira {base_seed} plugin "]
        if leaders:
            seeds.append(f"{leaders[0]} alternative ")
    elif platform == "hubspot":
        seeds = [f"hubspot {base_seed} ", f"hubspot {base_seed} integration ", f"hubspot {base_seed} app "]
        if leaders:
            seeds.append(f"{leaders[0]} hubspot alternative ")
    elif platform == "wordpress":
        seeds = [f"wordpress {base_seed} plugin ", f"wordpress {base_seed} "]
        if leaders:
            seeds.append(f"{leaders[0]} wordpress alternative ")
    else:
        seeds = [f"{base_seed} scraper ", f"{base_seed} api extractor "]

    # Deterministic high-intent fallback templates always included in candidate pool
    deterministic: list[str] = []
    if platform == "atlassian":
        deterministic.append(f"jira {base_seed}")
        deterministic.append(f"{base_seed} for jira")
        for l in leaders[:2]:
            deterministic.append(f"{l} alternative")
    elif platform == "hubspot":
        deterministic.append(f"hubspot {base_seed}")
        deterministic.append(f"hubspot {base_seed} integration")
        for l in leaders[:2]:
            deterministic.append(f"{l} alternative")
    elif platform == "wordpress":
        deterministic.append(f"wordpress {base_seed} plugin")
        for l in leaders[:2]:
            deterministic.append(f"{l} alternative")
    else:
        deterministic.append(f"{base_seed} scraper")
        deterministic.append(f"{base_seed} api")

    suggestions: list[str] = []
    async with httpx.AsyncClient(follow_redirects=True) as client:
        batches = await asyncio.gather(*[_google_suggest(client, s) for s in seeds], return_exceptions=True)
        for b in batches:
            if isinstance(b, list):
                suggestions.extend(b[:5])

    # Deduplicate while preserving priority: switching & commercial first, keep up to 1 trap if surfaced
    seen: set[str] = set()
    candidates: list[dict] = []
    for src, pool in (("suggest", suggestions), ("template", deterministic)):
        for raw in pool:
            q = re.sub(r"\s+", " ", raw).strip()
            key = q.lower()
            if not q or key in seen or len(q) > 80:
                continue
            seen.add(key)
            intent, trap_terms = classify_intent(q)
            candidates.append({"query": q, "intent": intent, "trap_terms": trap_terms, "source": src})

    order = {"switching": 0, "commercial": 1, "problem": 2, "free_info_trap": 3}
    candidates.sort(key=lambda c: (order.get(c["intent"], 9), 0 if c["source"] == "suggest" else 1, len(c["query"])))
    # Keep at most 2 free_info_trap items so real commercial/switching queries dominate the audit
    out: list[dict] = []
    traps = 0
    for c in candidates:
        if c["intent"] == "free_info_trap":
            if traps >= 2:
                continue
            traps += 1
        out.append(c)
        if len(out) >= limit:
            break
    return out


def score_supply_gate(query: str, total_results: int, items: list[dict]) -> dict:
    """Deterministic Live Supply Gate + Free-Info Trap verdict over live marketplace search hits.

    Each item in `items` has: title, url, rating (float|None), weak (bool), demand (float|None).
    """
    intent, trap_terms = classify_intent(query)
    exact_hits = sum(1 for it in items if _is_exact_title_match(query, it.get("title", "")))
    top5 = items[:5]
    weak_top5 = sum(1 for it in top5 if it.get("weak"))
    rated = [it["rating"] for it in top5 if it.get("rating") is not None]
    avg_rating = round(sum(rated) / len(rated), 2) if rated else None

    if intent == "free_info_trap":
        verdict = "BLOCKED"
        reason = f"Free-Info Trap ({', '.join(trap_terms)}) — high info-seeker noise, poor paid conversion"
    elif exact_hits >= 6 and weak_top5 == 0:
        verdict = "CROWDED"
        reason = f"{exact_hits}/10 exact-match titles and 0 weak rivals in top 5"
    elif exact_hits <= 3 and (weak_top5 >= 2 or total_results <= 25):
        verdict = "OPEN WEDGE"
        reason = f"Only {exact_hits} exact-match title(s); {weak_top5}/5 top results are weak, stale, or legacy Connect"
    elif exact_hits == 0 and total_results > 0:
        verdict = "OPEN WEDGE"
        reason = f"0 exact-match titles across {total_results} results — strong positioning gap"
    else:
        verdict = "CAUTION"
        reason = f"{exact_hits} exact-match title(s), {weak_top5}/5 weak top results ({total_results} total)"

    return {
        "query": query,
        "intent": intent,
        "trap_terms": trap_terms,
        "total_results": int(total_results),
        "exact_title_matches": int(exact_hits),
        "weak_top5": int(weak_top5),
        "avg_rating_top5": avg_rating,
        "verdict": verdict,
        "reason": reason,
        "top_results": top5[:3],
    }


def _cached_atlassian_connect_keys() -> set[str]:
    """Read legacy Connect app keys from already-loaded in-memory Atlassian cache (zero I/O)."""
    try:
        from .adapters import atlassian
        out: set[str] = set()
        for ls in atlassian._MEMO.values():
            for l in ls:
                if l.extra.get("connect"):
                    out.add(l.id)
        return out
    except Exception:
        return set()


def parse_atlassian_search_addon(addon: dict, connect_keys: set[str] | None = None,
                                 now: datetime | None = None) -> dict:
    """Parse one /rest/2/addons?hosting=cloud hit using native 1-5* scale (post-May 2026) + staleness + Connect EOL."""
    emb = addon.get("_embedded") or {}
    rev = emb.get("reviews") or {}
    dist = emb.get("distribution") or {}
    stars = rev.get("averageStars")
    rcount = int(rev.get("count") or 0)
    # Atlassian migrated /rest/2/addons ratings to native 1-5* on May 20, 2026 — never inflate by 1.25x.
    rating = round(float(stars), 2) if (stars is not None and rcount > 0) else None
    now = now or datetime.now(timezone.utc)
    stale = False
    lm = emb.get("lastModified") or ""
    if isinstance(lm, str) and len(lm) >= 10:
        try:
            dt = datetime.strptime(lm[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            stale = (now - dt).days > 365
        except ValueError:
            pass
    key = addon.get("key") or ""
    hosting = (addon.get("hosting") or {}).get("cloud") or {}
    is_connect = bool((hosting.get("connect") and not hosting.get("forge")) or (connect_keys and key in connect_keys))
    weak = bool((rating is not None and rating < 3.8) or stale or is_connect or rcount < 3)
    alt = ((addon.get("_links") or {}).get("alternate") or {}).get("href") or ""
    return {
        "title": addon.get("name", ""),
        "url": ("https://marketplace.atlassian.com" + alt) if alt.startswith("/") else alt,
        "rating": rating,
        "demand": dist.get("totalInstalls"),
        "weak": weak,
        "stale": stale,
        "connect": is_connect,
    }


async def audit_live_supply(query: str, platform: str, client: httpx.AsyncClient | None = None) -> dict:
    """Query the live official marketplace search API and apply the deterministic Supply Gate."""
    trap, _ = is_free_info_trap(query)
    if trap:
        return score_supply_gate(query, 0, [])

    close_client = client is None
    client = client or httpx.AsyncClient(follow_redirects=True)
    total = 0
    items: list[dict] = []
    try:
        if platform == "atlassian":
            # Strip leading 'jira'/'confluence' so Atlassian search matches the actual feature phrase
            search_q = re.sub(r"^\s*(jira|confluence|atlassian)\s+", "", query, flags=re.I).strip() or query
            url = ("https://marketplace.atlassian.com/rest/2/addons?hosting=cloud&limit=10&text="
                   + urllib.parse.quote(search_q))
            r = await client.get(url, headers=UA, timeout=8.0)
            if r.status_code == 200:
                d = r.json()
                total = int(d.get("count", 0))
                connect_keys = _cached_atlassian_connect_keys()
                now = datetime.now(timezone.utc)
                for a in (d.get("_embedded") or {}).get("addons") or []:
                    items.append(parse_atlassian_search_addon(a, connect_keys, now))
        elif platform == "wordpress":
            search_q = re.sub(r"^\s*(wordpress|wp)\s+|\s+plugin$", "", query, flags=re.I).strip() or query
            url = ("https://api.wordpress.org/plugins/info/1.2/?action=query_plugins"
                   f"&request[search]={urllib.parse.quote(search_q)}&request[per_page]=10")
            r = await client.get(url, headers=UA, timeout=8.0)
            if r.status_code == 200:
                d = r.json()
                total = int((d.get("info") or {}).get("results", 0))
                now = datetime.now(timezone.utc)
                for p in d.get("plugins") or []:
                    rc = int(p.get("num_ratings") or 0)
                    rating = round((p.get("rating", 0) / 20.0), 2) if rc > 0 else None
                    stale = False
                    lu = p.get("last_updated") or ""
                    m = re.match(r"(\d{4}-\d{2}-\d{2})", lu)
                    if m:
                        try:
                            dt = datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
                            stale = (now - dt).days > 365
                        except ValueError:
                            pass
                    weak = bool((rating is not None and rating < 3.8) or stale or rc < 5)
                    slug = p.get("slug", "")
                    items.append({
                        "title": re.sub(r"&#\d+;|&amp;", " ", p.get("name", "")),
                        "url": f"https://wordpress.org/plugins/{slug}/",
                        "rating": rating,
                        "demand": p.get("active_installs"),
                        "weak": weak,
                    })
        elif platform == "apify":
            url = "https://api.apify.com/v2/store?limit=10&search=" + urllib.parse.quote(query)
            r = await client.get(url, headers=UA, timeout=8.0)
            if r.status_code == 200:
                d = (r.json().get("data") or {})
                total = int(d.get("total", 0))
                for a in d.get("items") or []:
                    st = a.get("stats") or {}
                    rating = a.get("actorReviewRating")
                    users = st.get("totalUsers30Days") or st.get("totalUsers") or 0
                    weak = bool((rating is not None and float(rating) < 3.8) or users < 50)
                    uname, name = a.get("username", ""), a.get("name", "")
                    items.append({
                        "title": a.get("title") or name,
                        "url": f"https://apify.com/{uname}/{name}",
                        "rating": round(float(rating), 2) if rating is not None else None,
                        "demand": users,
                        "weak": weak,
                    })
        elif platform == "hubspot":
            from .adapters import hubspot as hs_mod
            all_hs = await hs_mod.full_marketplace(lambda _: None)
            qtoks = _query_tokens(query)
            scored = []
            for l in all_hs:
                tl = l.text.lower()
                hits = sum(1 for t in qtoks if t in tl)
                if qtoks and hits >= max(1, len(qtoks) - 1):
                    scored.append((hits, l.demand, l))
            scored.sort(key=lambda x: (-x[0], -x[1]))
            total = len(scored)
            for _, _, l in scored[:10]:
                weak = bool((l.rating is not None and l.rating < 3.8) or l.num_ratings < 5 or l.demand < 100)
                items.append({
                    "title": l.title,
                    "url": l.url,
                    "rating": round(float(l.rating), 2) if l.rating is not None else None,
                    "demand": int(l.demand),
                    "weak": weak,
                })
    except Exception:
        pass
    finally:
        if close_client:
            await client.aclose()
    return score_supply_gate(query, total, items)


def parse_atlassian_jac_payload(payload: dict) -> dict:
    """Parse Atlassian JAC REST search JSON into open demand threads + In-Progress landlord warnings."""
    threads: list[dict] = []
    in_progress: list[dict] = []
    for it in payload.get("issues") or []:
        key = it.get("key", "")
        f = it.get("fields") or {}
        summary = (f.get("summary") or "").strip()
        status = ((f.get("status") or {}).get("name") or "").strip()
        votes = int(((f.get("votes") or {}).get("votes")) or 0)
        updated = (f.get("updated") or "")[:10]
        row = {
            "source": "Atlassian JAC",
            "key": key,
            "title": summary,
            "url": f"https://jira.atlassian.com/browse/{key}",
            "votes": votes,
            "status": status,
            "updated": updated,
            "workaround_cue": bool(_WORKAROUND_THREAD_RE.search(summary)),
        }
        if status.lower() in ("in progress", "shipped", "closed", "done", "resolved"):
            in_progress.append(row)
        else:
            threads.append(row)
    return {
        "total_open": int(payload.get("total", len(threads) + len(in_progress))),
        "in_progress_warnings": in_progress,
        "threads": threads,
    }


def parse_wp_support_rss(xml_text: str, plugin_title: str = "") -> list[dict]:
    """Parse official wordpress.org/support/plugin/{slug}/feed/ RSS XML into clickable pain threads."""
    out: list[dict] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    for item in root.findall(".//item")[:6]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
        desc = re.sub(r"\s+", " ", desc).strip()[:160]
        pub = (item.findtext("pubDate") or "")[:16]
        if not title or not link:
            continue
        blob = f"{title} {desc}"
        out.append({
            "source": f"WP Support ({plugin_title[:28]})" if plugin_title else "WP Support",
            "title": title,
            "snippet": desc,
            "url": link,
            "votes": None,
            "status": "open thread",
            "updated": pub,
            "workaround_cue": bool(_WORKAROUND_THREAD_RE.search(blob)),
        })
    return out


async def fetch_pain_threads(keywords: list[str], platform: str,
                             competitors: list[dict] | None = None) -> dict:
    """Fetch live clickable buyer-pain threads from official zero-cost APIs."""
    kws = [re.sub(r"[^a-zA-Z0-9\s-]", "", k).strip() for k in (keywords or []) if len(k.strip()) >= 3][:2]
    threads: list[dict] = []
    in_progress: list[dict] = []
    total_open = 0

    async with httpx.AsyncClient(follow_redirects=True) as client:
        if platform == "atlassian" and kws:
            seen_keys: set[str] = set()
            for kw in kws:
                jql = (f'project in (JRACLOUD, CONFCLOUD, JSWCLOUD) AND status != Closed '
                       f'AND summary ~ "{kw}" ORDER BY votes DESC')
                url = ("https://jira.atlassian.com/rest/api/2/search?jql="
                       + urllib.parse.quote(jql) + "&maxResults=6&fields=summary,votes,status,updated")
                try:
                    r = await client.get(url, headers=UA, timeout=8.0)
                    if r.status_code == 200:
                        parsed = parse_atlassian_jac_payload(r.json())
                        total_open = max(total_open, parsed["total_open"])
                        for w in parsed["in_progress_warnings"]:
                            if w["key"] not in seen_keys:
                                seen_keys.add(w["key"])
                                in_progress.append(w)
                        for t in parsed["threads"]:
                            if t["key"] not in seen_keys:
                                seen_keys.add(t["key"])
                                threads.append(t)
                except Exception:
                    pass
            threads.sort(key=lambda t: -(t.get("votes") or 0))
            threads = threads[:8]

        elif platform == "wordpress":
            weak_comps = [c for c in (competitors or []) if c.get("status") in ("weak", "abandoned", "mixed")][:2]
            if not weak_comps:
                weak_comps = (competitors or [])[:2]
            for c in weak_comps:
                m = re.search(r"wordpress\.org/plugins/([^/]+)/?", c.get("url") or "")
                if not m:
                    continue
                slug = m.group(1)
                try:
                    r = await client.get(f"https://wordpress.org/support/plugin/{slug}/feed/", headers=UA, timeout=8.0)
                    if r.status_code == 200:
                        threads.extend(parse_wp_support_rss(r.text, c.get("title", slug)))
                except Exception:
                    pass
            if len(threads) < 3 and kws:
                url = ("https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=votes"
                       f"&q={urllib.parse.quote(kws[0])}&site=wordpress&pagesize=5")
                try:
                    r = await client.get(url, headers=UA, timeout=8.0)
                    if r.status_code == 200:
                        for it in r.json().get("items") or []:
                            title = it.get("title", "")
                            threads.append({
                                "source": "WP StackExchange",
                                "title": title,
                                "url": it.get("link", ""),
                                "votes": it.get("score", 0),
                                "status": "answered" if it.get("is_answered") else "unanswered",
                                "updated": "",
                                "workaround_cue": bool(_WORKAROUND_THREAD_RE.search(title)),
                            })
                except Exception:
                    pass
            threads = threads[:8]

        else:  # apify or general fallback -> GitHub public open issues
            if kws:
                q = f"{kws[0]} scraper is:issue is:open" if platform == "apify" else f"{kws[0]} is:issue is:open"
                url = f"https://api.github.com/search/issues?q={urllib.parse.quote(q)}&sort=comments&per_page=6"
                try:
                    r = await client.get(url, headers={**UA, "Accept": "application/vnd.github+json"}, timeout=8.0)
                    if r.status_code == 200:
                        d = r.json()
                        total_open = int(d.get("total_count", 0))
                        for it in d.get("items") or []:
                            title = it.get("title", "")
                            threads.append({
                                "source": "GitHub Issues",
                                "title": title,
                                "url": it.get("html_url", ""),
                                "votes": it.get("comments", 0),
                                "status": it.get("state", "open"),
                                "updated": (it.get("updated_at") or "")[:10],
                                "workaround_cue": bool(_WORKAROUND_THREAD_RE.search(title)),
                            })
                except Exception:
                    pass

    # Rank workaround-cue threads first within similar vote tiers
    threads.sort(key=lambda t: (0 if t.get("workaround_cue") else 1, -(t.get("votes") or 0)))
    return {
        "total_open": total_open or len(threads),
        "in_progress_warnings": in_progress[:4],
        "threads": threads[:8],
    }


def build_three_wedges(niche: dict, queries: list[dict], pain: dict, platform: str) -> list[dict]:
    """Deterministically compress niche evidence into 3 concrete, differentiated 1-2 day MVP wedges."""
    m = niche.get("metrics") or {}
    un = niche.get("unmet_needs") or {}
    wa = un.get("workarounds") or {}
    themes = un.get("themes") or []
    leader = m.get("leader") or (niche.get("competitors") or [{}])[0]
    leader_name = leader.get("title") or "the category leader"
    clean_leader = _clean_leader_name(leader_name) or leader_name[:32]
    label = niche.get("label") or "this niche"

    open_qs = [q for q in queries if q.get("verdict") == "OPEN WEDGE"]
    switch_qs = [q for q in queries if q.get("intent") == "switching" and q.get("verdict") != "BLOCKED"]
    best_q = (open_qs or switch_qs or [q for q in queries if q.get("verdict") != "BLOCKED"] or [{"query": label}])[0]["query"]
    threads = (pain or {}).get("threads") or []

    wedges: list[dict] = []

    # Wedge 1: Workaround / #1 Fixable Complaint Elimination
    if wa.get("count", 0) > 0 and wa.get("quotes"):
        quote = wa["quotes"][0][:140]
        wedges.append({
            "slot": 1,
            "angle": "Workaround Eliminator",
            "title": f"Replace the manual workaround around {clean_leader}",
            "target_query": best_q,
            "evidence": f"{wa['count']} verified review workaround(s): “{quote}”",
            "mvp_scope": f"1-2 day focused MVP that automates the exact export/spreadsheet hack users describe on {clean_leader}, with zero bloat.",
            "theory": f"Buyers already paying for {clean_leader} are hacking manual workarounds ({wa['count']} verified reviews) and will install a fast single-purpose fix.",
            "hypothesis": f"Ship a 1-2 day MVP eliminating the {clean_leader} workaround, share a 2-min demo in the pain threads above, and hit the pass mark in 14 days.",
        })
    elif themes:
        t0 = themes[0]
        wedges.append({
            "slot": 1,
            "angle": "Top Complaint Fix",
            "title": f"Beat {clean_leader} on “{t0['theme']}”",
            "target_query": best_q,
            "evidence": f"{t0['share']:.0%} of {un.get('negative_reviews', 0)} fixable negative reviews cite “{t0['theme']}”.",
            "mvp_scope": f"1-2 day minimalist MVP engineered specifically to eliminate “{t0['theme']}” with instant setup.",
            "theory": f"{t0['share']:.0%} of unhappy users in {label} complain about {t0['theme']}; a focused replacement wins immediate switches.",
            "hypothesis": f"Ship a 1-2 day MVP fixing “{t0['theme']}” for {label}, post demo in buyer threads, and hit real active installs in 14 days.",
        })
    else:
        wedges.append({
            "slot": 1,
            "angle": "Focused Micro-Tool",
            "title": f"Single-job fast alternative to {clean_leader}",
            "target_query": best_q,
            "evidence": f"{m.get('underserved_share', 0):.0%} displaceable demand across {m.get('listings', 0)} listings.",
            "mvp_scope": f"1-2 day sharp single-workflow MVP targeting “{best_q}” without enterprise setup.",
            "theory": f"Teams searching “{best_q}” want one job done cleanly instead of {clean_leader}'s heavy setup.",
            "hypothesis": f"Ship a focused MVP targeting “{best_q}” and reach active installs within 14 days.",
        })

    # Wedge 2: Highest-Voted Live Unmet Buyer Request / Switching Query
    top_thread = threads[0] if threads else None
    sq = (switch_qs[0]["query"] if switch_qs else f"{clean_leader} alternative")
    if top_thread:
        vtxt = f"{top_thread['votes']} votes" if top_thread.get("votes") is not None else top_thread.get("status", "open")
        wedges.append({
            "slot": 2,
            "angle": "Live Buyer-Request Wedge",
            "title": f"Build the top-requested missing feature ({vtxt})",
            "target_query": sq,
            "evidence": f"{top_thread['source']}: “{top_thread['title'][:110]}” ({vtxt}).",
            "mvp_scope": f"1-2 day targeted MVP solving “{top_thread['title'][:85]}” directly — share the live demo link right back to that thread.",
            "theory": f"Paying users explicitly asked for “{top_thread['title'][:90]}” ({vtxt}) and the platform hasn't shipped it.",
            "hypothesis": f"Ship a 1-2 day MVP answering “{top_thread['title'][:80]}”, share it directly with requesters, and convert real installs in 14 days.",
        })
    else:
        wedges.append({
            "slot": 2,
            "angle": "Direct Switching Wedge",
            "title": f"Position directly as the lightweight “{sq}”",
            "target_query": sq,
            "evidence": f"Switching query “{sq}” targets dissatisfied {clean_leader} buyers actively looking to move.",
            "mvp_scope": f"1-2 day drop-in alternative with 1-click migration/import from {clean_leader} and transparent pricing.",
            "theory": f"Dissatisfied users searching “{sq}” convert far faster than cold traffic when onboarding takes <2 minutes.",
            "hypothesis": f"Launch as a lightweight “{sq}” with 2-minute setup and hit active installs within 14 days.",
        })

    # Wedge 3: Structural / Architecture / Pricing Edge
    if platform == "atlassian" and (m.get("connect_share") or 0) > 0:
        wedges.append({
            "slot": 3,
            "angle": "Forge-Native Connect EOL Wedge",
            "title": "Runs-on-Atlassian Forge-native replacement (Connect EOL Jan 2027)",
            "target_query": best_q,
            "evidence": f"{m['connect_share']:.0%} of niche demand sits on legacy Connect apps facing mandatory Jan 2027 EOL.",
            "mvp_scope": "100% Atlassian Forge (₹0 hosting, zero external servers, instant security trust badge) solving the core workflow cleanly.",
            "theory": f"Enterprise admins auditing Connect apps before Jan 2027 EOL prefer a native Runs-on-Atlassian Forge replacement in {label}.",
            "hypothesis": f"Ship a Forge-native MVP for {label} highlighting zero external data egress and win active Cloud installs in 14 days.",
        })
    elif platform == "apify" and m.get("per_usage_only"):
        wedges.append({
            "slot": 3,
            "angle": "Flat-Rate Pricing Wedge",
            "title": "Predictable flat-monthly Actor vs volatile pay-per-event rivals",
            "target_query": best_q,
            "evidence": "All priced rivals charge per-event/usage — buyers fear runaway monthly bills.",
            "mvp_scope": "Clean Actor with predictable flat rental tier + schema-validated CSV/JSON output.",
            "theory": "Recurring automation buyers prefer predictable flat monthly billing over unpredictable pay-per-event pricing.",
            "hypothesis": f"Ship a flat-tier Actor targeting “{best_q}” and reach paid/active users in 14 days.",
        })
    elif (m.get("generalist_share") or 0) >= 0.33:
        wedges.append({
            "slot": 3,
            "angle": "Unbundle the Bloated Suite",
            "title": f"Unbundle the 1 core workflow out of {clean_leader}'s generalist suite",
            "target_query": best_q,
            "evidence": f"{m['generalist_share']:.0%} of top-3 leaders are bloated all-in-one suites charging for features small teams never touch.",
            "mvp_scope": f"1-2 day hyper-focused tool doing ONLY the #1 daily job in {label} at half the price & 10× faster UI.",
            "theory": f"Small/mid teams hate paying generalist suite pricing for a single workflow in {label}.",
            "hypothesis": f"Ship a single-job unbundled MVP for {label} and reach active installs in 14 days.",
        })
    else:
        wedges.append({
            "slot": 3,
            "angle": "Speed & Fresh-Maintenance Wedge",
            "title": f"Modern, zero-config replacement for stale/weak incumbents in {label}",
            "target_query": best_q,
            "evidence": f"{m.get('abandoned_share', 0):.0%} abandoned demand and {m.get('underserved_share', 0):.0%} displaceable share.",
            "mvp_scope": "1-2 day fast modern UI with free starter tier + 24h founder support replies.",
            "theory": f"Incumbents in {label} are slow or unresponsive; a fast modern replacement with 24h support wins switching teams.",
            "hypothesis": f"Ship a modern zero-config MVP for {label} with a free tier and hit active installs in 14 days.",
        })

    return wedges


async def deep_dive(niche: dict, platform: str, refresh: bool = False, ttl_days: float = 7.0) -> dict:
    """Run (or load cached) Stage-2 Buyer-Intent, Live Supply Gate, Pain Threads & 3 Wedges."""
    label = niche.get("label") or ""
    ckey = "dd:" + platform + ":" + hashlib.sha256(label.lower().encode()).hexdigest()[:16]
    if not refresh:
        cached = store.get_actor_meta([ckey], ttl_days=ttl_days).get(ckey)
        if cached and cached[0]:
            try:
                return json.loads(cached[0])
            except Exception:
                pass

    kws = niche.get("keywords") or [w.strip() for w in label.split("·") if w.strip()]
    seed = " ".join(kws[:2]) if kws else label
    leader_titles = [c.get("title", "") for c in (niche.get("competitors") or [])[:3]]

    raw_queries = await expand_buyer_queries(seed, platform, leader_titles, limit=8)
    async with httpx.AsyncClient(follow_redirects=True) as client:
        audited, pain = await asyncio.gather(
            asyncio.gather(*[audit_live_supply(q["query"], platform, client) for q in raw_queries]),
            fetch_pain_threads(kws, platform, niche.get("competitors") or []),
        )
    # Attach source tag and sort OPEN WEDGE first, BLOCKED last
    v_ord = {"OPEN WEDGE": 0, "CAUTION": 1, "CROWDED": 2, "BLOCKED": 3}
    queries = []
    for raw, aud in zip(raw_queries, audited):
        aud["source"] = raw["source"]
        queries.append(aud)
    queries.sort(key=lambda x: (v_ord.get(x["verdict"], 9), x["exact_title_matches"]))

    wedges = build_three_wedges(niche, queries, pain, platform)
    payload = {
        "niche_label": label,
        "platform": platform,
        "queries": queries,
        "pain": pain,
        "wedges": wedges,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "anti_leakage_note": "Live Stage-2 signal only — strictly isolated from EV ranking and T3 backtests.",
    }
    try:
        store.put_actor_meta({ckey: (json.dumps(payload), None)})
    except Exception:
        pass
    return payload


async def audit_query_standalone(query: str, platform: str) -> dict:
    """Keyword-first live buyer-intent check: Supply Gate + Free-Info Trap + related queries + pain threads."""
    q = re.sub(r"\s+", " ", (query or "").strip())
    if not q:
        raise ValueError("Enter a buyer search query first.")
    if platform not in ("atlassian", "wordpress", "apify", "hubspot"):
        raise ValueError("Platform must be atlassian, hubspot, wordpress, or apify.")

    core_toks = [w for w in re.findall(r"[a-zA-Z0-9]+", q.lower()) if w in _query_tokens(q)]
    pain_kws = [" ".join(core_toks[:2])] if len(core_toks) >= 2 else (core_toks[:1] or [q])
    if len(core_toks) >= 2:
        pain_kws.append(core_toks[1])

    async with httpx.AsyncClient(follow_redirects=True) as client:
        primary, related_raw, pain = await asyncio.gather(
            audit_live_supply(q, platform, client),
            expand_buyer_queries(q, platform, limit=5),
            fetch_pain_threads(pain_kws, platform, []),
        )
        # Audit up to 4 related queries (skipping exact duplicate of primary)
        rel_targets = [r for r in related_raw if r["query"].lower() != q.lower()][:4]
        rel_audited = await asyncio.gather(*[audit_live_supply(r["query"], platform, client) for r in rel_targets])

    return {
        "platform": platform,
        "primary": primary,
        "related": list(rel_audited),
        "pain": pain,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
