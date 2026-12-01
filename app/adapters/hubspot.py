"""HubSpot App Marketplace adapter (official public storefront RPC — ~2,778 apps, unflooded B2B).

No auth, ~2,778 Apps total (~47 pages of 60 -> full catalogue crawl takes ~6s, cached 7 days):
  - Exact live company installCount, overallRating, reviewCount, builtByHubSpot flag
  - Exact firstPublishedAt & lastPublishedAt from getListingDetailsV3 (cached in SQLite actor_meta)
  - Supports mode = 'all' | 'search' | 'category'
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

SEARCH_URL = (
    "https://app.hubspot.com/api/chirp-frontend-external/v1/gateway/"
    "com.hubspot.marketplace.personalization.rpc.PersonalizationPublicRpc/search"
)
DETAIL_V3_URL = (
    "https://app.hubspot.com/api/chirp-frontend-external/v1/gateway/"
    "com.hubspot.marketplace.listing.details.rpc.MarketplaceListingDetailsRpc/getListingDetailsV3"
)
UA = {
    "User-Agent": "opportunity-engine/8.0 (personal research tool)",
    "Content-Type": "application/json",
    "Accept": "application/json",
}
PAGE_SIZE = 60
CRAWL_STATS: dict = {}
_MEMO: dict[str, list[Listing]] = {}


def _clean(s: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _ms_to_iso(ms) -> Optional[str]:
    try:
        v = int(ms)
        if v <= 0:
            return None
        return datetime.fromtimestamp(v / 1000.0, tz=timezone.utc).date().isoformat()
    except Exception:
        return None


def _parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _search_body(offset: int, length: int = PAGE_SIZE, category: Optional[str] = None) -> dict:
    filters: dict = {
        "PRODUCT_TYPE": [{
            "values": ["APP"],
            "clause": "OR",
            "negation": False,
            "__typename": "com.hubspot.marketplace.search.models.filters.StringFilterQuery",
        }]
    }
    if category:
        filters["CATEGORY"] = [{
            "values": [category.upper().replace("-", "_")],
            "clause": "OR",
            "negation": False,
            "__typename": "com.hubspot.marketplace.search.models.filters.StringFilterQuery",
        }]
    return {
        "filter": {
            "filterGroups": [{"filtersByField": filters, "clause": "AND", "negation": False}],
            "clause": "AND",
            "negation": False,
        },
        "length": length,
        "offset": offset,
        "language": "en",
    }


def _compact(c: dict) -> dict:
    prods = c.get("products") or []
    p0 = prods[0] if prods else {}
    rev = c.get("reviewSummary") or {}
    slug = (c.get("slug") or str(c.get("listingId") or "")).strip()
    wf_actions = [w.get("name") for w in (p0.get("workflowActions") or []) if isinstance(w, dict) and w.get("name")]
    features = [str(f) for f in (p0.get("productFeatures") or []) if f]
    return {
        "slug": slug,
        "listingId": c.get("listingId"),
        "name": _clean(c.get("listingName")),
        "description": _clean(c.get("description")),
        "vendor": _clean(c.get("companyName") or c.get("providerName")),
        "installs": int(c.get("installCount") or 0),
        "rating": float(rev["overallRating"]) if rev.get("overallRating") is not None else None,
        "num_ratings": int(rev.get("reviewCount") or 0),
        "builtByHubSpot": bool(p0.get("builtByHubSpot")),
        "certified": bool(p0.get("certified")),
        "worksWithBreeze": bool(p0.get("worksWithBreeze")),
        "workflowActions": wf_actions[:6],
        "features": features[:6],
        "url": f"https://ecosystem.hubspot.com/marketplace/apps/{slug}" if slug else "https://ecosystem.hubspot.com/marketplace/apps",
    }


def _to_listing(d: dict) -> Listing:
    name = d["name"]
    num = int(d.get("num_ratings") or 0)
    rating = float(d["rating"]) if (d.get("rating") is not None and num > 0) else None
    wf = " ".join(d.get("workflowActions") or [])
    feats = " ".join(d.get("features") or [])
    cats = d.get("categories") or []
    text = " ".join([name, name, " ".join(cats), d.get("description") or "", wf, feats])
    return Listing(
        platform="hubspot",
        id=d["slug"],
        title=name,
        text=text,
        url=d["url"],
        author="HubSpot" if d.get("builtByHubSpot") else (d.get("vendor") or ""),
        demand=float(d.get("installs") or 0),
        rating=rating,
        num_ratings=num,
        last_updated=_parse_date(d.get("last_updated")),
        added=_parse_date(d.get("added")),
        extra={
            "categories": cats,
            "builtByHubSpot": bool(d.get("builtByHubSpot")),
            "certified": bool(d.get("certified")),
            "worksWithBreeze": bool(d.get("worksWithBreeze")),
            "pricing": {"model": "EXTERNAL_MOR"},
        },
    )


async def _post(client: httpx.AsyncClient, url: str, body: dict) -> httpx.Response:
    r = None
    for attempt in range(4):
        try:
            r = await client.post(url, json=body)
            if r.status_code in (429, 502, 503, 504):
                await asyncio.sleep(1.2 * (attempt + 1))
                continue
            return r
        except (httpx.HTTPError, asyncio.TimeoutError):
            if attempt == 3:
                raise
            await asyncio.sleep(1.2 * (attempt + 1))
    return r


async def full_marketplace(progress: Callable[[str], None], ttl_days: float = 7) -> list[Listing]:
    """All Apps on HubSpot App Marketplace (~2,778), cached on disk for `ttl_days`."""
    data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(data_dir, exist_ok=True)
    files = sorted(glob.glob(os.path.join(data_dir, "hubspot_apps_*.json.gz")))
    if files and time.time() - os.path.getmtime(files[-1]) < ttl_days * 86400:
        path = files[-1]
        if path in _MEMO:
            return [Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in _MEMO[path]]
        with gzip.open(path, "rt", encoding="utf-8") as f:
            raw = json.load(f)
        ls = [_to_listing(d) for d in raw]
        _MEMO[path] = ls
        CRAWL_STATS.clear()
        CRAWL_STATS.update({"crawled": len(raw), "reported_total": len(raw), "coverage": 1.0})
        progress(f"Loaded cached HubSpot App Marketplace ({len(raw):,} apps)")
        return [Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in ls]

    async with httpx.AsyncClient(timeout=30, headers=UA) as client:
        first_r = await _post(client, SEARCH_URL, _search_body(0, PAGE_SIZE))
        first_r.raise_for_status()
        first = (first_r.json().get("data") or {})
        total = int(first.get("total") or 0)
        rows = [_compact(c) for c in (first.get("cards") or [])]
        offsets = list(range(PAGE_SIZE, total, PAGE_SIZE))
        progress(f"Crawling HubSpot App Marketplace: {total:,} apps, {len(offsets) + 1} pages (cached {ttl_days:.0f} days)")
        sem = asyncio.Semaphore(6)
        done = [1]

        async def fetch_page(off: int):
            async with sem:
                r = await _post(client, SEARCH_URL, _search_body(off, PAGE_SIZE))
                done[0] += 1
                if done[0] % 15 == 0:
                    progress(f"  … {done[0]}/{len(offsets) + 1} pages")
                if r.status_code != 200:
                    return []
                return [_compact(c) for c in ((r.json().get("data") or {}).get("cards") or [])]

        for chunk in await asyncio.gather(*[fetch_page(o) for o in offsets]):
            rows.extend(chunk)

    # Deduplicate by slug
    seen: dict[str, dict] = {}
    for row in rows:
        if row["slug"] and row["slug"] not in seen:
            seen[row["slug"]] = row
    dedup = list(seen.values())

    stamp = time.strftime("%Y%m%d", time.gmtime())
    out = os.path.join(data_dir, f"hubspot_apps_{stamp}.json.gz")
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump(dedup, f)
    ls = [_to_listing(d) for d in dedup]
    _MEMO[out] = ls
    CRAWL_STATS.clear()
    CRAWL_STATS.update({
        "crawled": len(dedup),
        "reported_total": total,
        "coverage": len(dedup) / total if total else 1.0,
    })
    progress(f"Cached {len(dedup):,} HubSpot apps ({len(dedup) / max(total, 1):.0%} coverage)")
    return [Listing(**{**l.__dict__, "extra": dict(l.extra)}) for l in ls]


async def listing_dates(slugs: list[str], progress: Callable[[str], None]) -> dict[str, tuple[Optional[str], Optional[str]]]:
    """Fetch exact firstPublishedAt & lastPublishedAt via getListingDetailsV3 (cached in SQLite)."""
    uniq = sorted({s for s in slugs if s})
    if not uniq:
        return {}
    prefixed = [f"hs:{s}" for s in uniq]
    cached = store.get_actor_meta(prefixed, ttl_days=30)
    out: dict[str, tuple[Optional[str], Optional[str]]] = {}
    missing: list[str] = []
    for s in uniq:
        hit = cached.get(f"hs:{s}")
        if hit:
            out[s] = hit
        else:
            missing.append(s)

    if not missing:
        return out

    progress(f"Fetching exact HubSpot launch dates for {len(missing):,} sampled apps (cached 30d)")
    sem = asyncio.Semaphore(8)
    fresh: dict[str, tuple[Optional[str], Optional[str]]] = {}

    async with httpx.AsyncClient(timeout=20, headers=UA) as client:
        async def one(slug: str):
            async with sem:
                try:
                    r = await _post(client, DETAIL_V3_URL, {"slug": slug, "language": "en"})
                    if r.status_code != 200:
                        fresh[f"hs:{slug}"] = (None, None)
                        out[slug] = (None, None)
                        return
                    val = (((r.json().get("data") or {}).get("listing") or {}).get("value") or {})
                    cr = _ms_to_iso((val.get("firstPublishedAt") or {}).get("value"))
                    mo = _ms_to_iso((val.get("lastPublishedAt") or {}).get("value"))
                    fresh[f"hs:{slug}"] = (cr, mo)
                    out[slug] = (cr, mo)
                except Exception:
                    fresh[f"hs:{slug}"] = (None, None)
                    out[slug] = (None, None)

        await asyncio.gather(*[one(s) for s in missing])

    if fresh:
        store.put_actor_meta(fresh)
    return out


async def ingest(mode: str, value: Optional[str], limit: int, progress: Callable[[str], None]) -> list[Listing]:
    all_ls = await full_marketplace(progress)
    if mode == "search" and value:
        toks = [t for t in re.findall(r"[a-z0-9]+", value.lower()) if len(t) >= 2]
        if toks:
            all_ls = [l for l in all_ls if all(t in l.text.lower() for t in toks)]
    elif mode == "category" and value:
        # Query live category filter directly for exact category membership
        async with httpx.AsyncClient(timeout=25, headers=UA) as client:
            r = await _post(client, SEARCH_URL, _search_body(0, 120, category=value))
            if r.status_code == 200:
                cards = ((r.json().get("data") or {}).get("cards") or [])
                slugs = {c.get("slug") for c in cards if c.get("slug")}
                if slugs:
                    all_ls = [l for l in all_ls if l.id in slugs]
    all_ls.sort(key=lambda l: -l.demand)
    return all_ls[:limit]
