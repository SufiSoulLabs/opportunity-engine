"""Apify Store adapter (public, keyless store API)."""
from __future__ import annotations

import asyncio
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


def _to_listing(it: dict) -> Listing:
    st = it.get("stats") or {}
    cnt = int(st.get("actorReviewCount") or 0)
    rating = float(st.get("actorReviewRating") or 0) if cnt > 0 else None
    title = it.get("title") or it.get("name") or ""
    desc = it.get("description") or ""
    cats = [c for c in (it.get("categories") or []) if c != "RUN"]
    return Listing(
        platform="apify",
        id=it.get("id") or f"{it.get('username')}/{it.get('name')}",
        title=title,
        text=" ".join([title, title, it.get("name", "").replace("-", " "), desc[:200]]),
        url=it.get("url") or f"https://apify.com/{it.get('username')}/{it.get('name')}",
        author=it.get("userFullName") or it.get("username") or "",
        demand=float(st.get("totalUsers30Days") or 0),
        rating=rating,
        num_ratings=cnt,
        extra={
            "users7": int(st.get("totalUsers7Days") or 0),
            "users30": int(st.get("totalUsers30Days") or 0),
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
    params: dict = {"limit": PAGE, "sortBy": "popularity"}
    if mode == "search":
        params["search"] = value
        params.pop("sortBy")  # relevance for searches
    elif mode == "category":
        params["category"] = value

    async with httpx.AsyncClient(timeout=60, headers=UA) as client:
        first = (await client.get(API, params={**params, "offset": 0})).json()["data"]
        total = int(first.get("total") or 0)
        want = min(max_listings, total)
        progress(f"Apify Store reports {total:,} actors in scope; ingesting top {want:,}")
        sem = asyncio.Semaphore(4)

        async def page(off: int):
            async with sem:
                r = await client.get(API, params={**params, "offset": off})
                r.raise_for_status()
                return r.json()["data"]

        rest = await asyncio.gather(*(page(o) for o in range(PAGE, want, PAGE)))

    seen, out = set(), []
    for d in [first, *rest]:
        for it in d.get("items", []):
            lst = _to_listing(it)
            if lst.id not in seen:
                seen.add(lst.id)
                out.append(lst)
    return out[:want]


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


async def full_store(progress: Callable[[str], None], ttl_days: float = 7) -> list[Listing]:
    """Every actor in the store (~120k), cached on disk.

    The store's search endpoint is hard-capped at 100 popularity-sorted results, which
    silently drops failed entrants. The unfiltered listing pages through everything, so it
    is the unbiased sampling frame for entrant cohorts.
    """
    import glob
    import gzip
    import json
    import os
    import time

    data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(data_dir, exist_ok=True)
    files = sorted(glob.glob(os.path.join(data_dir, "apify_store_*.json.gz")))
    if files and time.time() - os.path.getmtime(files[-1]) < ttl_days * 86400:
        with gzip.open(files[-1], "rt") as f:
            raw = json.load(f)
        progress(f"Loaded cached full Apify store ({len(raw):,} actors)")
        return [_to_listing(it) for it in raw]

    keep = ("id", "name", "title", "username", "userFullName", "url", "description", "categories",
            "stats", "notice", "isVerified", "currentPricingInfo")
    params = {"limit": PAGE, "sortBy": "popularity"}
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
    progress(f"Crawled {len(raw):,} actors")
    return [_to_listing(it) for it in raw]
