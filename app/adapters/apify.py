"""Apify Store adapter (public, keyless store API)."""
from __future__ import annotations

import asyncio
import os
from typing import Callable, Optional

import httpx

from ..models import Listing

API = "https://api.apify.com/v2/store"
PAGE = 1000
UA = {"User-Agent": "opportunity-engine/0.1 (+research tool)"}


def _pricing(item: dict) -> dict:
    info = item.get("currentPricingInfo") or {}
    model = info.get("pricingModel") or "FREE"
    out = {"model": model}
    if model == "FLAT_PRICE_PER_MONTH":
        out["usd_month"] = info.get("pricePerUnitUsd")
    elif model == "PRICE_PER_DATASET_ITEM":
        out["usd_per_1k_results"] = round((info.get("pricePerUnitUsd") or 0) * 1000, 3)
    elif model == "PAY_PER_EVENT":
        events = ((info.get("pricingPerEvent") or {}).get("actorChargeEvents") or {})
        for ev in events.values():
            if ev.get("isPrimaryEvent"):
                price = ev.get("eventPriceUsd")
                if price is None:
                    tiers = ev.get("eventTieredPricingUsd") or {}
                    price = (tiers.get("FREE") or {}).get("tieredEventPriceUsd")
                if price is not None:
                    out["usd_per_1k_events"] = round(price * 1000, 3)
                break
    return out


def _users30(st: dict) -> tuple[float, str]:
    """30-day users. Since the Oct-2026 Store API change these fields "may be absent":
    fall back to the 7- or 90-day count, and return NaN (unknown, not zero) if all are missing."""
    if st.get("totalUsers30Days") is not None:
        return float(st["totalUsers30Days"]), "measured"
    if st.get("totalUsers7Days") is not None:
        return float(st["totalUsers7Days"]) * 30 / 7, "imputed"
    if st.get("totalUsers90Days") is not None:
        return float(st["totalUsers90Days"]) / 3, "imputed"
    return float("nan"), "missing"


def _to_listing(it: dict) -> Listing:
    st = it.get("stats") or {}
    cnt = int(st.get("actorReviewCount") or 0)
    rating = float(st.get("actorReviewRating") or 0) if cnt > 0 else None
    title = it.get("title") or it.get("name") or ""
    desc = it.get("description") or ""
    cats = [c for c in (it.get("categories") or []) if c != "RUN"]
    demand, demand_src = _users30(st)
    return Listing(
        platform="apify",
        id=it.get("id") or f"{it.get('username')}/{it.get('name')}",
        title=title,
        text=" ".join([title, title, (it.get("name") or "").replace("-", " "), desc[:200]]),
        url=it.get("url") or f"https://apify.com/{it.get('username')}/{it.get('name')}",
        author=it.get("userFullName") or it.get("username") or "",
        demand=demand,
        rating=rating,
        num_ratings=cnt,
        extra={
            "demand_source": demand_src,
            "username": (it.get("username") or "").lower(),
            "users7": int(st.get("totalUsers7Days") or 0),
            "users30": int(demand) if demand == demand else 0,
            "users90": int(st.get("totalUsers90Days") or 0),
            "users_total": int(st.get("totalUsers") or 0),
            "runs_total": int(st.get("totalRuns") or 0),
            "notice": it.get("notice") or "NONE",
            "verified": bool(it.get("isVerified")),
            "categories": cats,
            "pricing": _pricing(it),
        },
    )


async def ingest(mode: str, value: Optional[str], max_listings: int,
                 progress: Callable[[str], None]) -> list[Listing]:
    """Top listings in scope by measured 30-day users.

    Since Nov-2026 the Store API ignores `sortBy` (listings come back in "store order") and
    search returns one page of <=100. So popularity order is computed locally from the cached
    full store; only free-text search still uses the API.
    """
    if mode == "search":
        async with httpx.AsyncClient(timeout=60, headers=UA) as client:
            r = await client.get(API, params={"limit": 100, "search": value})
            r.raise_for_status()
            items = r.json()["data"].get("items", [])
        out = [_to_listing(it) for it in items]
        progress(f"Apify search returns at most 100 actors (API limit); got {len(out)} for “{value}”")
        out = [l for l in out if l.demand == l.demand]
        return sorted(out, key=lambda l: -l.demand)[:max_listings]

    full = await full_store(progress)
    if mode == "category" and value:
        want_cat = value.upper()
        hit = [l for l in full if want_cat in (l.extra.get("categories") or [])]
        if len(hit) < 50:   # category IDs changed in Oct-2026: match old slugs by word stems
            stems = [t[:4] for t in want_cat.split("_") if len(t) >= 3]
            hit = [l for l in full if any(all(s in c for s in stems) for c in (l.extra.get("categories") or []))]
        full = hit
    full = [l for l in full if l.demand == l.demand]          # drop unknown demand (NaN)
    full.sort(key=lambda l: -l.demand)
    progress(f"{len(full):,} actors in scope; taking the top {min(max_listings, len(full)):,} by 30-day users")
    return full[:max_listings]


async def actor_details(ids: list[str], progress: Callable[[str], None]) -> dict[str, tuple]:
    """createdAt / modifiedAt per actor id (public endpoint), cached in SQLite."""
    from .. import config, store  # local import to avoid a cycle at module load

    ids = list(dict.fromkeys(ids))
    cached = store.get_actor_meta(ids, config.ACTOR_META_TTL_DAYS)
    missing = [i for i in ids if i not in cached]
    fetched: dict[str, tuple] = {}
    if missing:
        progress(f"Fetching creation/update dates for {len(missing):,} actors "
                 f"({len(cached):,} cached)")
        sem = asyncio.Semaphore(8)
        async with httpx.AsyncClient(timeout=30, headers=UA) as client:
            async def one(aid: str):
                async with sem:
                    for attempt in range(6):
                        try:
                            r = await client.get(f"https://api.apify.com/v2/acts/{aid}")
                        except httpx.HTTPError:
                            await asyncio.sleep(1 + attempt)
                            continue
                        if r.status_code == 429:
                            await asyncio.sleep(0.5 * 2 ** attempt)
                            continue
                        if r.status_code == 200:
                            d = r.json().get("data") or {}
                            fetched[aid] = (d.get("createdAt"), d.get("modifiedAt"))
                        else:
                            fetched[aid] = (None, None)
                        return

            await asyncio.gather(*(one(i) for i in missing))
        store.put_actor_meta(fetched)
    return {**cached, **fetched}


CRAWL_STATS: dict = {}            # coverage of the last full-store load (shown in diagnostics)
_MEMO: dict = {}                  # cache file -> parsed listings (ingest + cohorts share one parse)


async def _reported_total(client: httpx.AsyncClient) -> Optional[int]:
    try:
        r = await client.get(API, params={"limit": 1})
        r.raise_for_status()
        return int(r.json()["data"].get("total") or 0) or None
    except (httpx.HTTPError, KeyError, ValueError):
        return None


def _set_stats(listings: list[Listing], reported: Optional[int], path: str) -> None:
    n = len(listings)
    imputed = sum(1 for l in listings if l.extra.get("demand_source") == "imputed")
    missing = sum(1 for l in listings if l.extra.get("demand_source") == "missing")
    CRAWL_STATS.clear()
    CRAWL_STATS.update({"crawled": n, "reported_total": reported,
                        "coverage": (n / reported) if reported else None,
                        "demand_imputed": imputed, "demand_missing": missing,
                        "file": os.path.basename(path)})


async def full_store(progress: Callable[[str], None], ttl_days: float = 7) -> list[Listing]:
    """Every actor in the store (~120k), cached on disk.

    The store's search endpoint is hard-capped at 100 results, which silently drops failed
    entrants. The unfiltered listing pages through everything, so it is the unbiased
    sampling frame for entrant cohorts. Coverage (crawled / API-reported total) is recorded,
    because since Nov-2026 the listing comes in "store order" and paging could drift.
    """
    import glob
    import gzip
    import json
    import time

    data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(data_dir, exist_ok=True)
    files = sorted(glob.glob(os.path.join(data_dir, "apify_store_*.json.gz")))
    if files and time.time() - os.path.getmtime(files[-1]) < ttl_days * 86400:
        path = files[-1]
        if path not in _MEMO:
            with gzip.open(path, "rt") as f:
                raw = json.load(f)
            _MEMO.clear()
            _MEMO[path] = [_to_listing(it) for it in raw]
        listings = _MEMO[path]
        async with httpx.AsyncClient(timeout=30, headers=UA) as client:
            reported = await _reported_total(client)
        _set_stats(listings, reported, path)
        progress(f"Loaded cached full Apify store ({len(listings):,} actors"
                 + (f"; store reports {reported:,} → {len(listings) / reported:.0%} coverage)" if reported else ")"))
        return listings

    keep = ("id", "name", "title", "username", "userFullName", "url", "description", "categories",
            "stats", "notice", "isVerified", "currentPricingInfo")
    params = {"limit": PAGE}
    async with httpx.AsyncClient(timeout=90, headers=UA) as client:
        async def get(off: int) -> dict:
            for attempt in range(8):
                try:
                    r = await client.get(API, params={**params, "offset": off})
                    if r.status_code == 429 or r.status_code >= 500:
                        await asyncio.sleep(min(60, 2 * 2 ** attempt))
                        continue
                    r.raise_for_status()
                    return r.json()["data"]
                except (httpx.TransportError, httpx.TimeoutException):
                    await asyncio.sleep(min(60, 2 * 2 ** attempt))
            raise RuntimeError(f"Apify store kept failing at offset {off}")

        first = await get(0)
        total = int(first.get("total") or 0)
        progress(f"Crawling the full Apify store: {total:,} actors (cached for {ttl_days:.0f} days)")
        sem = asyncio.Semaphore(4)
        done = [0]

        async def page(off: int):
            async with sem:
                d = await get(off)
                done[0] += 1
                if done[0] % 25 == 0:
                    progress(f"  store crawl {done[0]}/{total // PAGE} pages")
                return d

        rest = await asyncio.gather(*(page(o) for o in range(PAGE, total, PAGE)))
    raw, seen = [], set()
    for d in [first, *rest]:
        for it in d.get("items", []):
            if it.get("id") and it["id"] not in seen:
                seen.add(it["id"])
                row = {k: it.get(k) for k in keep}
                row["description"] = (row.get("description") or "")[:300]
                raw.append(row)
    path = os.path.join(data_dir, f"apify_store_{time.strftime('%Y%m%d')}.json.gz")
    with gzip.open(path, "wt") as f:
        json.dump(raw, f)
    listings = [_to_listing(it) for it in raw]
    _MEMO.clear()
    _MEMO[path] = listings
    _set_stats(listings, total or None, path)
    progress(f"Crawled {len(raw):,} of {total:,} actors ({len(raw) / max(total, 1):.0%} coverage)")
    return listings
