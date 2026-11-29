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
