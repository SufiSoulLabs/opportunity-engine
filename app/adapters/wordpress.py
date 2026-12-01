"""wordpress.org plugin directory adapter (public, keyless APIs)."""
from __future__ import annotations

import asyncio
import html
import re
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

import httpx

from .. import clock
from ..models import Listing

API = "https://api.wordpress.org/plugins/info/1.2/"
STATS = "https://api.wordpress.org/stats/plugin/1.0/downloads.php"
REVIEWS_FEED = "https://wordpress.org/support/plugin/{slug}/reviews/feed/"
PER_PAGE = 250
UA = {"User-Agent": "opportunity-engine/0.1 (+research tool)"}


async def _get(client: httpx.AsyncClient, url: str, params: Optional[dict] = None,
               tries: int = 7) -> httpx.Response:
    """GET with polite backoff on 429/5xx (honours Retry-After). Raises after `tries`."""
    for attempt in range(tries):
        try:
            r = await client.get(url, params=params)
            if r.status_code == 429 or r.status_code >= 500:
                wait = float(r.headers.get("retry-after") or 0) or min(60, 2 * 2 ** attempt)
                await asyncio.sleep(wait)
                continue
            r.raise_for_status()
            return r
        except (httpx.TransportError, httpx.TimeoutException):
            await asyncio.sleep(min(60, 2 * 2 ** attempt))
    raise RuntimeError(f"wordpress.org kept rate-limiting/failing after {tries} tries: {url}")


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
        first = (await _get(client, API, {**params, "request[page]": 1})).json()
        total_pages = int(first.get("info", {}).get("pages", 1))
        pages = min(pages_needed, total_pages)
        progress(f"wordpress.org reports {first.get('info', {}).get('results', '?')} plugins in scope; "
                 f"ingesting {pages} page(s)")
        results = [first]
        sem = asyncio.Semaphore(3)

        async def page(n: int):
            async with sem:
                r = await _get(client, API, {**params, "request[page]": n})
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
    sem = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=30, headers=UA) as client:
        async def one(slug: str):
            async with sem:
                try:
                    r = await _get(client, STATS, {"slug": slug, "limit": 181}, tries=4)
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
                    r = await _get(client, REVIEWS_FEED.format(slug=slug), tries=4)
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
    return (clock.now() - dt).days


CRAWL_STATS: dict = {}   # coverage of the last full-directory load (diagnostics)


async def full_directory(progress: Callable[[str], None], ttl_days: float = 7) -> list[Listing]:
    """Every plugin in the directory (browse=new pages through all ~80k), cached on disk.

    This is the unbiased sampling frame for entrant cohorts: failed entrants with ~0
    installs are included, unlike popularity/relevance-ranked queries.
    """
    import glob
    import gzip
    import json
    import os
    import time

    data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(data_dir, exist_ok=True)
    files = sorted(glob.glob(os.path.join(data_dir, "wp_directory_*.json.gz")))
    if files and time.time() - os.path.getmtime(files[-1]) < ttl_days * 86400:
        with gzip.open(files[-1], "rt") as f:
            raw = json.load(f)
        reported = None
        try:
            async with httpx.AsyncClient(timeout=30, headers=UA) as client:
                probe = (await _get(client, API, {"action": "query_plugins", "request[per_page]": 1,
                                                  "request[browse]": "new"})).json()
                reported = int(probe["info"]["results"])
        except Exception:   # coverage is a diagnostic; never fail the run over it
            pass
        CRAWL_STATS.clear()
        CRAWL_STATS.update({"crawled": len(raw), "reported_total": reported,
                            "coverage": len(raw) / reported if reported else None})
        progress(f"Loaded cached full directory ({len(raw):,} plugins"
                 + (f"; directory reports {reported:,} → {len(raw) / reported:.0%} coverage)" if reported else ")"))
        return [_to_listing(p) for p in raw]

    keep = ("slug", "name", "short_description", "tags", "author", "active_installs", "rating",
            "num_ratings", "ratings", "support_threads", "support_threads_resolved", "last_updated",
            "added", "tested", "downloaded")
    params = {"action": "query_plugins", "request[per_page]": PER_PAGE, "request[browse]": "new",
              "request[fields][description]": 0, "request[fields][sections]": 0,
              "request[fields][banners]": 0, "request[fields][icons]": 0,
              "request[fields][screenshots]": 0, "request[fields][versions]": 0}
    async with httpx.AsyncClient(timeout=90, headers=UA) as client:
        first = (await _get(client, API, {**params, "request[page]": 1})).json()
        pages = int(first["info"]["pages"])
        progress(f"Crawling the full wordpress.org directory: {first['info']['results']:,} plugins, "
                 f"{pages} pages (cached for {ttl_days:.0f} days)")
        sem = asyncio.Semaphore(3)
        done = [0]

        async def page(n: int):
            async with sem:
                r = await _get(client, API, {**params, "request[page]": n}, tries=9)
                done[0] += 1
                if done[0] % 50 == 0:
                    progress(f"  directory crawl {done[0]}/{pages} pages")
                return r.json().get("plugins", [])

        results = [first.get("plugins", [])] + await asyncio.gather(*(page(n) for n in range(2, pages + 1)))
    raw, seen = [], set()
    for res in results:
        for p in res:
            if p.get("slug") and p["slug"] not in seen:
                seen.add(p["slug"])
                raw.append({k: p.get(k) for k in keep})
    path = os.path.join(data_dir, f"wp_directory_{time.strftime('%Y%m%d')}.json.gz")
    with gzip.open(path, "wt") as f:
        json.dump(raw, f)
    CRAWL_STATS.clear()
    rep = int(first["info"]["results"])
    CRAWL_STATS.update({"crawled": len(raw), "reported_total": rep, "coverage": len(raw) / rep if rep else None})
    progress(f"Crawled {len(raw):,} of {rep:,} plugins")
    return [_to_listing(p) for p in raw]
