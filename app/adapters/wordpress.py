"""wordpress.org plugin directory adapter (public, keyless APIs)."""
from __future__ import annotations

import asyncio
import html
import re
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

import httpx

from ..models import Listing

API = "https://api.wordpress.org/plugins/info/1.2/"
STATS = "https://api.wordpress.org/stats/plugin/1.0/downloads.php"
REVIEWS_FEED = "https://wordpress.org/support/plugin/{slug}/reviews/feed/"
PER_PAGE = 250
UA = {"User-Agent": "opportunity-engine/0.1 (+research tool)"}


def _parse_updated(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d %I:%M%p GMT", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _strip(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def _to_listing(p: dict) -> Listing:
    tags = list((p.get("tags") or {}).values()) if isinstance(p.get("tags"), dict) else []
    name = _strip(p.get("name", ""))
    short = _strip(p.get("short_description", ""))
    num = int(p.get("num_ratings") or 0)
    rating = (p.get("rating") or 0) / 20.0 if num > 0 else None
    return Listing(
        platform="wordpress",
        id=p["slug"],
        title=name,
        # Title + tags repeated so they dominate clustering over marketing copy
        text=" ".join([name, name, " ".join(tags), " ".join(tags), short]),
        url=f"https://wordpress.org/plugins/{p['slug']}/",
        author=_strip(p.get("author", "")),
        demand=float(p.get("active_installs") or 0),
        rating=rating,
        num_ratings=num,
        last_updated=_parse_updated(p.get("last_updated")),
        added=_parse_updated(p.get("added")),
        extra={
            "ratings": p.get("ratings") or {},
            "support_threads": int(p.get("support_threads") or 0),
            "support_threads_resolved": int(p.get("support_threads_resolved") or 0),
            "tags": tags,
            "tested": p.get("tested"),
            "downloaded": p.get("downloaded"),
        },
    )


async def ingest(mode: str, value: Optional[str], max_listings: int,
                 progress: Callable[[str], None]) -> list[Listing]:
    params = {"action": "query_plugins", "request[per_page]": PER_PAGE,
              "request[fields][description]": 0, "request[fields][sections]": 0,
              "request[fields][banners]": 0, "request[fields][icons]": 0,
              "request[fields][screenshots]": 0, "request[fields][versions]": 0}
    if mode == "search":
        params["request[search]"] = value
    elif mode == "tag":
        params["request[tag]"] = value
    else:
        params["request[browse]"] = value or "popular"

    pages_needed = max(1, -(-max_listings // PER_PAGE))
    async with httpx.AsyncClient(timeout=40, headers=UA) as client:
        first = (await client.get(API, params={**params, "request[page]": 1})).json()
        total_pages = int(first.get("info", {}).get("pages", 1))
        pages = min(pages_needed, total_pages)
        progress(f"wordpress.org reports {first.get('info', {}).get('results', '?')} plugins in scope; "
                 f"ingesting {pages} page(s)")
        results = [first]
        sem = asyncio.Semaphore(6)

        async def page(n: int):
            async with sem:
                r = await client.get(API, params={**params, "request[page]": n})
                r.raise_for_status()
                return r.json()

        results += await asyncio.gather(*(page(n) for n in range(2, pages + 1)))

    seen, out = set(), []
    for res in results:
        for p in res.get("plugins", []):
            if p.get("slug") and p["slug"] not in seen:
                seen.add(p["slug"])
                out.append(_to_listing(p))
    return out[:max_listings]


async def download_trends(slugs: list[str], progress: Callable[[str], None]) -> dict[str, float]:
    """Last-90-day vs prior-90-day downloads ratio per plugin (raw, not yet normalized)."""
    out: dict[str, float] = {}
    sem = asyncio.Semaphore(12)
    async with httpx.AsyncClient(timeout=30, headers=UA) as client:
        async def one(slug: str):
            async with sem:
                try:
                    r = await client.get(STATS, params={"slug": slug, "limit": 181})
                    data = r.json()
                except Exception:
                    return
                if not isinstance(data, dict) or len(data) < 120:
                    return
                days = sorted(data.items())
                vals = [float(v or 0) for _, v in days][-180:]
                recent, prior = sum(vals[-90:]), sum(vals[:-90])
                if prior > 0 and recent > 0:
                    out[slug] = recent / prior

        await asyncio.gather(*(one(s) for s in slugs))
    progress(f"Measured 180-day download trends for {len(out)}/{len(slugs)} plugins")
    return out


_ITEM = re.compile(r"<item>(.*?)</item>", re.S)
_TITLE = re.compile(r"<title>(.*?)</title>", re.S)
_DESC = re.compile(r"<description>\s*<!\[CDATA\[(.*?)\]\]>", re.S)
_RATING = re.compile(r"Rating:\s*(\d)\s*star")
_DATE = re.compile(r"<pubDate>(.*?)</pubDate>")


async def recent_reviews(slugs: list[str]) -> dict[str, list[dict]]:
    """Most recent ~30 reviews per plugin from the public forum RSS feed."""
    out: dict[str, list[dict]] = {}
    sem = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as client:
        async def one(slug: str):
            async with sem:
                try:
                    r = await client.get(REVIEWS_FEED.format(slug=slug))
                    xml = r.text
                except Exception:
                    return
            items = []
            for raw in _ITEM.findall(xml):
                desc = _DESC.search(raw)
                body = desc.group(1) if desc else ""
                rm = _RATING.search(body)
                if not rm:
                    continue
                body = re.sub(r"<p>\s*Replies:.*?</p>|<p>Rating:.*?</p>", " ", body, flags=re.S)
                tm, dm = _TITLE.search(raw), _DATE.search(raw)
                title = _strip(tm.group(1)) if tm else ""
                title = re.sub(r"^\[[^\]]*\]\s*|\(\d stars?\)$", "", title).strip()
                items.append({"plugin": slug, "rating": int(rm.group(1)), "title": title,
                              "body": _strip(body)[:1200], "date": dm.group(1) if dm else ""})
            out[slug] = items

        await asyncio.gather(*(one(s) for s in slugs))
    return out


def days_since(dt: Optional[datetime]) -> Optional[int]:
    if not dt:
        return None
    return (datetime.now(timezone.utc) - dt).days
