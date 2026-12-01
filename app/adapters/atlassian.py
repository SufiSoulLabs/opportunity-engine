"""Atlassian Cloud Marketplace adapter (Jira, Confluence, JSM, Bitbucket — official public REST v2).

No auth, no scraping, ~7,870 Cloud apps total:
  - Full catalogue crawl takes ~20s (cached 7 days, ~100% coverage)
  - Real per-user-tier pricing from /pricing/cloud/live (replaces guessed ARPU!)
  - Real 1-3* complaint reviews from /reviews (feeds reviews.mine directly)
  - Real launch dates from oldest Cloud version in /versions (cached in SQLite)
  - Legacy Connect flag (Connect reaches End of Support Jan 2027, 25% fee vs 0% for Forge up to $1M)
"""
from __future__ import annotations

import asyncio
import glob
import gzip
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Callable, Optional

import httpx

from .. import store
from ..models import Listing

BASE = "https://marketplace.atlassian.com/rest/2"
UA = {"User-Agent": "opportunity-engine/1.0 (personal research tool)"}
PAGE_SIZE = 50
CRAWL_STATS: dict = {}
_MEMO: dict[str, list[Listing]] = {}


def _parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _clean(s: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _compact(a: dict) -> dict:
    emb = a.get("_embedded") or {}
    dist = emb.get("distribution") or {}
    rev = emb.get("reviews") or {}
    ver = emb.get("version") or {}
    rel = ver.get("release") or {}
    dep = ver.get("deployment") or {}
    vendor = (emb.get("vendor") or {}).get("name") or ""
    cats = [c.get("name") for c in (emb.get("categories") or []) if c.get("name")]
    alt = ((a.get("_links") or {}).get("alternate") or {}).get("href") or ""
    return {
        "key": a.get("key") or "",
        "name": _clean(a.get("name")),
        "tagLine": _clean(a.get("tagLine")),
        "summary": _clean(a.get("summary")),
        "vendor": _clean(vendor),
        "categories": cats,
        "installs": int(dist.get("totalInstalls") or 0),
        "downloads": int(dist.get("downloads") or 0),
        "rating": float(rev["averageStars"]) if rev.get("averageStars") is not None else None,
        "num_ratings": int(rev.get("count") or 0),
        "last_updated": rel.get("date"),
        "payment": ver.get("paymentModel") or "free",
        "connect": bool(dep.get("connect")),
        "url": f"https://marketplace.atlassian.com{alt}" if alt.startswith("/") else f"https://marketplace.atlassian.com/search?query={a.get('key', '')}",
    }


def _to_listing(d: dict) -> Listing:
    name = d["name"]
    cats = d.get("categories") or []
    num = int(d.get("num_ratings") or 0)
    rating = float(d["rating"]) if (d.get("rating") is not None and num > 0) else None
    text = " ".join([name, name, " ".join(cats), " ".join(cats), d.get("tagLine") or "", d.get("summary") or ""])
    return Listing(
        platform="atlassian",
        id=d["key"],
        title=name,
        text=text,
        url=d["url"],
        author=d.get("vendor") or "",
        demand=float(d.get("installs") or 0),
        rating=rating,
        num_ratings=num,
        last_updated=_parse_date(d.get("last_updated")),
        added=None,   # filled by version_dates() for cohort sample
        extra={
            "categories": cats,
            "downloads": d.get("downloads") or 0,
            "payment": d.get("payment") or "free",
            "connect": bool(d.get("connect")),
            "pricing": {"model": "PAID_VIA_ATLASSIAN" if d.get("payment") == "atlassian" else (d.get("payment") or "FREE").upper()},
        },
    )


async def _get(client: httpx.AsyncClient, url: str, params: Optional[dict] = None) -> httpx.Response:
    for attempt in range(4):
        try:
            r = await client.get(url, params=params)
            if r.status_code in (429, 502, 503, 504):
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            return r
        except (httpx.HTTPError, asyncio.TimeoutError):
            if attempt == 3:
                raise
            await asyncio.sleep(1.5 * (attempt + 1))
    return r


async def full_marketplace(progress: Callable[[str], None], ttl_days: float = 7) -> list[Listing]:
    """All Cloud apps on Atlassian Marketplace (~7,870), cached on disk for `ttl_days`."""
    data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(data_dir, exist_ok=True)
    files = sorted(glob.glob(os.path.join(data_dir, "atlassian_cloud_*.json.gz")))
    if files and time.time() - os.path.getmtime(files[-1]) < ttl_days * 86400:
        path = files[-1]
        if path in _MEMO:
            return [Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in _MEMO[path]]
        with gzip.open(path, "rt") as f:
            raw = json.load(f)
        reported = None
        try:
            async with httpx.AsyncClient(timeout=20, headers=UA) as client:
                probe = (await _get(client, f"{BASE}/addons", {"hosting": "cloud", "limit": 1})).json()
                reported = int(probe.get("count") or 0)
        except Exception:
            pass
        ls = [_to_listing(d) for d in raw]
        _MEMO[path] = ls
        CRAWL_STATS.clear()
        CRAWL_STATS.update({"crawled": len(raw), "reported_total": reported,
                            "coverage": len(raw) / reported if reported else None})
        progress(f"Loaded cached Atlassian Cloud marketplace ({len(raw):,} apps"
                 + (f"; marketplace reports {reported:,} → {len(raw) / reported:.0%} coverage)" if reported else ")"))
        return [Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in ls]

    params = {"hosting": "cloud", "limit": PAGE_SIZE, "withVersion": "true"}
    async with httpx.AsyncClient(timeout=45, headers=UA) as client:
        first = (await _get(client, f"{BASE}/addons", {**params, "offset": 0})).json()
        total = int(first.get("count") or 0)
        offsets = list(range(PAGE_SIZE, total, PAGE_SIZE))
        progress(f"Crawling Atlassian Cloud Marketplace: {total:,} apps, {len(offsets) + 1} pages (cached {ttl_days:.0f} days)")
        rows = [_compact(a) for a in (first.get("_embedded") or {}).get("addons") or []]
        sem = asyncio.Semaphore(6)
        done = [1]

        async def page(off: int):
            async with sem:
                r = await _get(client, f"{BASE}/addons", {**params, "offset": off})
                done[0] += 1
                if done[0] % 40 == 0:
                    progress(f"  … {done[0]}/{len(offsets) + 1} pages")
                if r.status_code != 200:
                    return []
                return [_compact(a) for a in (r.json().get("_embedded") or {}).get("addons") or []]

        for chunk in await asyncio.gather(*(page(o) for o in offsets)):
            rows.extend(chunk)

    seen: set[str] = set()
    uniq = []
    for d in rows:
        if d["key"] and d["key"] not in seen:
            seen.add(d["key"])
            uniq.append(d)
    path = os.path.join(data_dir, f"atlassian_cloud_{time.strftime('%Y%m%d')}.json.gz")
    with gzip.open(path, "wt") as f:
        json.dump(uniq, f)
    ls = [_to_listing(d) for d in uniq]
    _MEMO[path] = ls
    CRAWL_STATS.clear()
    CRAWL_STATS.update({"crawled": len(uniq), "reported_total": total,
                        "coverage": len(uniq) / total if total else None})
    progress(f"Cached {len(uniq):,} Atlassian Cloud apps ({len(uniq) / max(total, 1):.0%} coverage)")
    return [Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in ls]


_RANKS_MEMO: dict[str, dict[str, dict[str, int]]] = {}


async def marketplace_ranks(progress: Callable[[str], None], limit: int = 500,
                            ttl_days: float = 7) -> dict[str, dict[str, int]]:
    """Fetch official Atlassian Cloud top-`limit` `trending` (live momentum) and `top-grossing` (real revenue) ranks."""
    data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(data_dir, exist_ok=True)
    files = sorted(glob.glob(os.path.join(data_dir, "atlassian_ranks_*.json.gz")))
    if files and time.time() - os.path.getmtime(files[-1]) < ttl_days * 86400:
        path = files[-1]
        if path in _RANKS_MEMO:
            return _RANKS_MEMO[path]
        with gzip.open(path, "rt") as f:
            data = json.load(f)
        _RANKS_MEMO[path] = data
        return data

    out: dict[str, dict[str, int]] = {"trending": {}, "top_grossing": {}}
    sem = asyncio.Semaphore(6)
    offsets = list(range(0, limit, PAGE_SIZE))

    async def pull(client: httpx.AsyncClient, flt: str, off: int):
        async with sem:
            r = await _get(client, f"{BASE}/addons", {"hosting": "cloud", "filter": flt, "limit": PAGE_SIZE, "offset": off})
            if r.status_code != 200:
                return off, []
            ads = (r.json().get("_embedded") or {}).get("addons") or []
            return off, [a.get("key") for a in ads if a.get("key")]

    async with httpx.AsyncClient(timeout=30, headers=UA) as client:
        for flt, slot in (("trending", "trending"), ("top-grossing", "top_grossing")):
            chunks = await asyncio.gather(*(pull(client, flt, o) for o in offsets))
            for off, keys in sorted(chunks):
                for idx, k in enumerate(keys):
                    out[slot].setdefault(k, off + idx + 1)

    path = os.path.join(data_dir, f"atlassian_ranks_{time.strftime('%Y%m%d')}.json.gz")
    with gzip.open(path, "wt") as f:
        json.dump(out, f)
    _RANKS_MEMO[path] = out
    progress(f"Cached Atlassian live ranks: {len(out['trending'])} trending, {len(out['top_grossing'])} top-grossing")
    return out


async def ingest(mode: str, value: Optional[str], max_listings: int,
                 progress: Callable[[str], None]) -> list[Listing]:
    if mode == "product" and value:
        # Filter cleanly using Atlassian's official application= parameter (jira, confluence, bitbucket...)
        params = {"hosting": "cloud", "application": value, "limit": PAGE_SIZE, "withVersion": "true"}
        async with httpx.AsyncClient(timeout=45, headers=UA) as client:
            first = (await _get(client, f"{BASE}/addons", {**params, "offset": 0})).json()
            total = int(first.get("count") or 0)
            want = min(total, max_listings * 2)   # pull extra so sorting by installs gets the real head
            offsets = list(range(PAGE_SIZE, want, PAGE_SIZE))
            progress(f"Atlassian {value} Cloud reports {total:,} apps; pulling {len(offsets) + 1} pages")
            rows = [_compact(a) for a in (first.get("_embedded") or {}).get("addons") or []]
            sem = asyncio.Semaphore(6)

            async def page(off: int):
                async with sem:
                    r = await _get(client, f"{BASE}/addons", {**params, "offset": off})
                    return [_compact(a) for a in (r.json().get("_embedded") or {}).get("addons") or []] if r.status_code == 200 else []

            for chunk in await asyncio.gather(*(page(o) for o in offsets)):
                rows.extend(chunk)
        seen: set[str] = set()
        ls = [_to_listing(d) for d in rows if d["key"] and not (d["key"] in seen or seen.add(d["key"]))]
        ls.sort(key=lambda l: -l.demand)
        return ls[:max_listings]

    full = await full_marketplace(progress)
    if mode == "search" and value:
        terms = [w for w in re.findall(r"[a-z0-9]+", value.lower()) if len(w) >= 2]
        full = [l for l in full if all(t in l.text.lower() for t in terms)]
    elif mode == "category" and value:
        v = value.lower().replace("-", " ")
        full = [l for l in full if any(v in c.lower() for c in (l.extra.get("categories") or []))]
    full.sort(key=lambda l: -l.demand)
    progress(f"{len(full):,} Atlassian Cloud apps in scope; taking the top {min(len(full), max_listings):,} by active installs")
    return full[:max_listings]


async def version_dates(keys: list[str], progress: Callable[[str], None]) -> dict[str, tuple[Optional[str], Optional[str]]]:
    """Fetch (first_cloud_release_iso, latest_release_iso) for each app key; cached in SQLite."""
    from .. import config
    keys = list(dict.fromkeys(keys))
    pref = [f"atl:{k}" for k in keys]
    cached_raw = store.get_actor_meta(pref, config.ACTOR_META_TTL_DAYS)
    cached = {k.removeprefix("atl:"): v for k, v in cached_raw.items()}
    todo = [k for k in keys if k not in cached]
    if not todo:
        return cached
    progress(f"Fetching launch dates for {len(todo):,} Atlassian apps ({len(cached):,} cached)")
    fresh: dict[str, tuple[Optional[str], Optional[str]]] = {}
    sem = asyncio.Semaphore(10)

    async def one(client: httpx.AsyncClient, key: str):
        async with sem:
            try:
                dates: list[str] = []
                latest = None
                r = await _get(client, f"{BASE}/addons/{key}/versions", {"limit": 1})
                if r.status_code == 200:
                    d = r.json()
                    cnt = int(d.get("count") or 0)
                    vers = (d.get("_embedded") or {}).get("versions") or []
                    latest = ((vers[0].get("release") or {}).get("date")) if vers else None
                    if latest:
                        dates.append(latest[:10])
                    if cnt > 1:
                        r2 = await _get(client, f"{BASE}/addons/{key}/versions", {"limit": 1, "offset": cnt - 1})
                        if r2.status_code == 200:
                            v2 = (r2.json().get("_embedded") or {}).get("versions") or []
                            od = ((v2[0].get("release") or {}).get("date")) if v2 else None
                            if od:
                                dates.append(od[:10])
                # Forge migrations often prune old /versions history; oldest /reviews date catches
                # 2014-2023 veterans masquerading as 2025 newcomers!
                rv = await _get(client, f"{BASE}/addons/{key}/reviews", {"limit": 1})
                if rv.status_code == 200:
                    rd = rv.json()
                    rcnt = int(rd.get("count") or 0)
                    if rcnt > 0:
                        rv2 = await _get(client, f"{BASE}/addons/{key}/reviews", {"limit": 1, "offset": rcnt - 1})
                        if rv2.status_code == 200:
                            revs = (rv2.json().get("_embedded") or {}).get("reviews") or []
                            rdate = (revs[0].get("date") or "")[:10] if revs else ""
                            if len(rdate) == 10:
                                dates.append(rdate)
                fresh[key] = (min(dates) if dates else None, latest)
            except Exception:
                fresh[key] = (None, None)

    async with httpx.AsyncClient(timeout=30, headers=UA) as client:
        for i in range(0, len(todo), 150):
            batch = todo[i:i + 150]
            await asyncio.gather(*(one(client, k) for k in batch))
            store.put_actor_meta({f"atl:{k}": fresh[k] for k in batch if k in fresh})
    cached.update(fresh)
    return cached


def parse_monthly_price_for_team(pricing_json: dict, team_users: int = 25) -> Optional[float]:
    """Convert Atlassian /pricing/cloud/live response into USD/month for a `team_users`-seat site."""
    items = pricing_json.get("items") or []
    # Prefer monthly (monthsValid==1) or annual (monthsValid==12) tier closest to team_users (and >= 15)
    cands = []
    for it in items:
        uc = it.get("unitCount") or 0
        amt = it.get("amount")
        mo = it.get("monthsValid") or 1
        if amt is None or amt <= 0 or uc < 15:
            continue
        monthly = (float(amt) / float(mo)) * (team_users / float(uc))
        cands.append((abs(uc - team_users), 0 if mo == 1 else 1, monthly))
    if cands:
        cands.sort()
        return round(cands[0][2], 2)
    # Fallback: perUnit pricing bands
    pu = (pricing_json.get("perUnit") or {}).get("items") or []
    for it in pu:
        amt = it.get("amount")
        mo = it.get("monthsValid") or 1
        if amt is not None and amt > 0:
            return round((float(amt) / float(mo)) * team_users, 2)
    return None


async def niche_pricing(keys: list[str], team_users: int = 25) -> dict[str, float]:
    """Fetch REAL monthly USD price (for a typical `team_users`-seat team) for paid Cloud apps; cached in SQLite."""
    from .. import config
    keys = list(dict.fromkeys(keys))
    out: dict[str, float] = {}
    if not keys:
        return out
    pref = [f"atlp:{team_users}:{k}" for k in keys]
    cached_raw = store.get_actor_meta(pref, config.ACTOR_META_TTL_DAYS)
    todo: list[str] = []
    for k in keys:
        pk = f"atlp:{team_users}:{k}"
        if pk in cached_raw:
            v = cached_raw[pk][0]
            if v is not None:
                try:
                    p = float(v)
                    if p > 0:
                        out[k] = p
                except ValueError:
                    pass
        else:
            todo.append(k)
    if not todo:
        return out
    sem = asyncio.Semaphore(8)
    fresh_cache: dict[str, tuple[Optional[str], Optional[str]]] = {}

    async def one(client: httpx.AsyncClient, key: str):
        async with sem:
            try:
                r = await _get(client, f"{BASE}/addons/{key}/pricing/cloud/live")
                if r.status_code != 200:
                    fresh_cache[f"atlp:{team_users}:{key}"] = (None, None)
                    return
                p = parse_monthly_price_for_team(r.json(), team_users)
                if p is not None and p > 0:
                    out[key] = p
                    fresh_cache[f"atlp:{team_users}:{key}"] = (str(p), None)
                else:
                    fresh_cache[f"atlp:{team_users}:{key}"] = (None, None)
            except Exception:
                return

    async with httpx.AsyncClient(timeout=20, headers=UA) as client:
        await asyncio.gather(*(one(client, k) for k in todo))
    if fresh_cache:
        store.put_actor_meta(fresh_cache)
    return out


async def recent_reviews(keys: list[str], limit: int = 30) -> dict[str, list[dict]]:
    """Fetch recent reviews (1-5*) + vendor reply flag for top incumbents (Rules 12 & 14; 0 extra calls)."""
    keys = list(dict.fromkeys(keys))
    out: dict[str, list[dict]] = {}
    sem = asyncio.Semaphore(6)

    async def one(client: httpx.AsyncClient, key: str):
        async with sem:
            try:
                r = await _get(client, f"{BASE}/addons/{key}/reviews", {"limit": limit})
                if r.status_code != 200:
                    return
                revs = []
                for rv in (r.json().get("_embedded") or {}).get("reviews") or []:
                    stars = int(rv.get("stars") or 5)
                    txt = _clean(rv.get("review"))
                    responded = bool((rv.get("_embedded") or {}).get("response"))
                    rdate = (rv.get("date") or "")[:10] or None
                    if stars <= 3 and len(txt) < 15:
                        # Still count rating & response stats even if review text is empty
                        revs.append({"title": f"{stars}★ review", "body": txt, "rating": stars,
                                     "date": rdate, "responded": responded, "has_text": False})
                    else:
                        revs.append({"title": f"{stars}★ review", "body": txt, "rating": stars,
                                     "date": rdate, "responded": responded, "has_text": bool(txt)})
                if revs:
                    out[key] = revs
            except Exception:
                return

    async with httpx.AsyncClient(timeout=25, headers=UA) as client:
        await asyncio.gather(*(one(client, k) for k in keys))
    return out
