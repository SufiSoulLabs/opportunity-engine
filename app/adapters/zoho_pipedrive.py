"""Public catalog crawlers for twin B2B CRM marketplaces: Zoho CRM & Pipedrive (v9.0).

Strictly honest supply-vacuum adapters:
  - Zoho CRM Marketplace (`marketplace.zoho.com/getdata`): ~1,255 extensions, clean public JSON.
    Does NOT publish raw install counts; used strictly for 100%-coverage supply vacuum & rating weakness.
  - Pipedrive Marketplace (public Algolia `apps-live` index): ~546 apps, single-call public JSON.
    Does NOT publish raw install counts; used strictly for 100%-coverage supply vacuum & rating weakness.
  - Both cached on disk in `data/` with a 7-day TTL.
"""
from __future__ import annotations

import asyncio
import glob
import gzip
import json
import os
import re
import time
from datetime import datetime
from typing import Callable, Optional

import httpx

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data")

ZOHO_URL = "https://marketplace.zoho.com/getdata"
ZOHO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; opportunity-engine/9.0)",
    "Referer": "https://marketplace.zoho.com/app/crm",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

PIPEDRIVE_ALGOLIA_URL = (
    "https://3ucuw784iz-dsn.algolia.net/1/indexes/*/queries"
    "?x-algolia-api-key=7c883ce90bcb1bcf471cb4a91df5d42a"
    "&x-algolia-application-id=3UCUW784IZ"
)
PIPEDRIVE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; opportunity-engine/9.0)",
    "Content-Type": "application/json",
    "Accept": "application/json",
}

_MEMO: dict[str, tuple[float, list[dict]]] = {}


def _clean(s: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _parse_zoho_date(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    raw = str(s).strip()
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _compact_zoho(e: dict) -> dict:
    ns = _clean(e.get("namespace"))
    num_r = int(e.get("ratingCount") or 0)
    raw_avg = e.get("avgrating")
    rating = float(raw_avg) if (raw_avg is not None and num_r > 0 and float(raw_avg) > 0) else None
    eid = str(e.get("ext_uuid") or e.get("extensionId") or ns or "").strip()
    return {
        "id": eid,
        "store": "zoho",
        "title": _clean(e.get("title")),
        "tagline": _clean(e.get("tagline")),
        "description": "",
        "category": _clean(e.get("categoryName")),
        "company": _clean(e.get("companyNameSpace") or e.get("companyName")),
        "rating": round(rating, 2) if rating is not None else None,
        "num_ratings": num_r,
        "pricing": _clean(e.get("pricing") or "Free"),
        "published_date": _parse_zoho_date(e.get("publishedDate")),
        "url": f"https://marketplace.zoho.com/app/crm/{ns}" if ns else "https://marketplace.zoho.com/app/crm",
    }


def _compact_pipedrive(h: dict) -> dict:
    scores = ((h.get("ratings") or {}).get("scores") or h.get("scores") or {})
    total_scores = int(scores.get("total") or 0)
    written_reviews = int(h.get("reviews") or 0)
    num_r = max(written_reviews, total_scores)
    raw_avg = scores.get("average")
    rating = float(raw_avg) if (raw_avg is not None and num_r > 0 and float(raw_avg) > 0) else None
    cats = [c.get("name") for c in (h.get("categories") or []) if isinstance(c, dict) and c.get("name")]
    jtbd = [c.get("name") for c in (h.get("jtbd_categories") or []) if isinstance(c, dict) and c.get("name")]
    ap = _clean(h.get("app_path"))
    url = f"https://www.pipedrive.com/en/marketplace{ap}" if ap.startswith("/") else "https://www.pipedrive.com/en/marketplace"
    return {
        "id": str(h.get("objectID") or ap or _clean(h.get("name"))).strip(),
        "store": "pipedrive",
        "title": _clean(h.get("name")),
        "tagline": _clean(h.get("tagline")),
        "description": _clean(h.get("description")),
        "categories": cats,
        "jtbd_categories": jtbd,
        "category": cats[0] if cats else "",
        "company": _clean(h.get("company_name")),
        "rating": round(rating, 2) if rating is not None else None,
        "num_ratings": num_r,
        "num_reviews": written_reviews,
        "pricing": "",
        "published_date": None,
        "url": url,
    }


def _load_cached(prefix: str, ttl_days: float) -> Optional[list[dict]]:
    os.makedirs(DATA_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(DATA_DIR, f"{prefix}_*.json.gz")))
    if not files:
        return None
    latest = files[-1]
    mtime = os.path.getmtime(latest)
    if time.time() - mtime >= ttl_days * 86400:
        return None
    memo = _MEMO.get(latest)
    if memo and memo[0] == mtime:
        return memo[1]
    with gzip.open(latest, "rt", encoding="utf-8") as f:
        data = json.load(f)
    _MEMO[latest] = (mtime, data)
    return data


def _save_cache(prefix: str, rows: list[dict]) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d", time.gmtime())
    out = os.path.join(DATA_DIR, f"{prefix}_{stamp}.json.gz")
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump(rows, f)
    _MEMO[out] = (os.path.getmtime(out), rows)
    return out


async def _get_retry(client: httpx.AsyncClient, url: str, params: dict) -> Optional[httpx.Response]:
    for attempt in range(4):
        try:
            r = await client.get(url, params=params)
            if r.status_code in (429, 502, 503, 504):
                await asyncio.sleep(1.0 * (attempt + 1))
                continue
            return r
        except (httpx.HTTPError, asyncio.TimeoutError):
            if attempt == 3:
                return None
            await asyncio.sleep(1.0 * (attempt + 1))
    return None


async def fetch_zoho_crm(
    progress: Optional[Callable[[str], None]] = None,
    ttl_days: float = 7.0,
    refresh: bool = False,
) -> list[dict]:
    """Fetch complete Zoho CRM Marketplace catalog (~1,255 extensions), cached 7 days."""
    if not refresh:
        cached = _load_cached("zoho_crm", ttl_days)
        if cached is not None:
            if progress:
                progress(f"Loaded cached Zoho CRM Marketplace ({len(cached):,} extensions)")
            return cached

    base_params = {
        "limit": 50,
        "product": "crm",
        "plan": "All",
        "price": "All",
        "rating": 0,
        "categoryId": -1,
        "pageaction": "viewall",
        "deployment": 0,
    }

    async with httpx.AsyncClient(timeout=25, headers=ZOHO_HEADERS, follow_redirects=True) as client:
        r0 = await _get_retry(client, ZOHO_URL, {**base_params, "startFrom": 0})
        if not r0 or r0.status_code != 200 or not r0.text.strip():
            raise RuntimeError("Zoho CRM Marketplace returned an empty or error response.")
        d0 = r0.json()
        total = int(d0.get("totalExtensions") or 0)
        sd0 = d0.get("serviceDetails") or []
        page0 = (sd0[0].get("extensionDetails") or []) if sd0 else []
        rows = [_compact_zoho(e) for e in page0 if isinstance(e, dict)]

        # Zoho serves 15 items per page with 1-item overlap at multiples of 15; step=14 guarantees zero skipped items.
        step = max(1, len(page0) - 1) if len(page0) >= 2 else 14
        offsets = list(range(step, total + 1, step))
        if progress:
            progress(f"Crawling Zoho CRM Marketplace: {total:,} extensions across {len(offsets) + 1} pages")

        sem = asyncio.Semaphore(6)

        async def fetch_page(off: int) -> list[dict]:
            async with sem:
                r = await _get_retry(client, ZOHO_URL, {**base_params, "startFrom": off})
                if not r or r.status_code != 200 or not r.text.strip():
                    return []
                try:
                    d = r.json()
                except Exception:
                    return []
                sd = d.get("serviceDetails") or []
                exts = (sd[0].get("extensionDetails") or []) if sd else []
                return [_compact_zoho(e) for e in exts if isinstance(e, dict)]

        for chunk in await asyncio.gather(*[fetch_page(o) for o in offsets]):
            rows.extend(chunk)

    seen: dict[str, dict] = {}
    for row in rows:
        key = row["id"] or row["title"].lower()
        if key and key not in seen:
            seen[key] = row
    dedup = list(seen.values())
    _save_cache("zoho_crm", dedup)
    if progress:
        progress(f"Cached {len(dedup):,} Zoho CRM extensions")
    return dedup


async def fetch_pipedrive(
    progress: Optional[Callable[[str], None]] = None,
    ttl_days: float = 7.0,
    refresh: bool = False,
) -> list[dict]:
    """Fetch complete Pipedrive Marketplace catalog (~546 apps) via public Algolia index, cached 7 days."""
    if not refresh:
        cached = _load_cached("pipedrive_apps", ttl_days)
        if cached is not None:
            if progress:
                progress(f"Loaded cached Pipedrive Marketplace ({len(cached):,} apps)")
            return cached

    rows: list[dict] = []
    async with httpx.AsyncClient(timeout=25, headers=PIPEDRIVE_HEADERS) as client:
        page = 0
        while True:
            body = {
                "requests": [{
                    "indexName": "apps-live",
                    "params": f"query=&hitsPerPage=1000&page={page}",
                }]
            }
            r = await client.post(PIPEDRIVE_ALGOLIA_URL, json=body)
            r.raise_for_status()
            res = (r.json().get("results") or [{}])[0]
            hits = res.get("hits") or []
            for h in hits:
                if isinstance(h, dict) and h.get("is_visible", True) is not False:
                    rows.append(_compact_pipedrive(h))
            nb_pages = int(res.get("nbPages") or 1)
            page += 1
            if page >= nb_pages or not hits:
                break

    seen: dict[str, dict] = {}
    for row in rows:
        key = row["id"] or row["title"].lower()
        if key and key not in seen:
            seen[key] = row
    dedup = list(seen.values())
    _save_cache("pipedrive_apps", dedup)
    if progress:
        progress(f"Cached {len(dedup):,} Pipedrive Marketplace apps")
    return dedup


async def load_hubspot_raw(
    progress: Optional[Callable[[str], None]] = None,
    ttl_days: float = 14.0,
    refresh: bool = False,
) -> list[dict]:
    """Load raw HubSpot catalog dicts (exact live company install counts) from disk or live fetch."""
    if not refresh:
        cached = _load_cached("hubspot_apps", ttl_days)
        if cached is not None:
            return cached
    from . import hubspot
    await hubspot.full_marketplace(progress or (lambda _m: None), ttl_days=0 if refresh else ttl_days)
    cached = _load_cached("hubspot_apps", ttl_days=30.0)
    return cached or []


PIPEDRIVE_KB_SITEMAP = "https://support.pipedrive.com/en-sitemap.xml"
ZOHO_PORTAL_ORG_ID = "60041003425"
ZOHO_KB_SEARCH_URL = "https://help.zoho.com/portal/api/kbArticles/search"
ZOHO_COMM_SEARCH_URL = "https://help.zoho.com/portal/api/communityTopics/search"
_VERIFY_MEMO: dict[str, tuple[float, dict]] = {}
_WORKAROUND_RE = re.compile(
    r"\b(workaround|deluge|custom function|script|manually|manual|spreadsheet|excel|zapier|make\.com|not possible|cannot|can't|missing|feature request|years)\b",
    re.I,
)


async def fetch_pipedrive_kb_articles(
    progress: Optional[Callable[[str], None]] = None,
    ttl_days: float = 7.0,
    refresh: bool = False,
) -> list[dict]:
    """Fetch official Pipedrive English Knowledge Base sitemap (~567 articles) to catch native-feature mirages."""
    if not refresh:
        cached = _load_cached("pipedrive_kb", ttl_days)
        if cached is not None:
            return cached

    rows: list[dict] = []
    try:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Mozilla/5.0 (compatible; opportunity-engine/10.0)"}, follow_redirects=True) as client:
            r = await client.get(PIPEDRIVE_KB_SITEMAP)
            if r.status_code == 200:
                urls = re.findall(r"<loc>(https://support\.pipedrive\.com/en/article/[^<]+)</loc>", r.text)
                seen = set()
                for u in urls:
                    slug = u.rsplit("/article/", 1)[-1].strip().rstrip("/")
                    if not slug or slug in seen:
                        continue
                    seen.add(slug)
                    title = re.sub(r"[-_]+", " ", slug).strip().capitalize()
                    rows.append({"slug": slug.lower(), "title": title, "url": u.strip()})
    except Exception:
        return []

    if rows:
        _save_cache("pipedrive_kb", rows)
        if progress:
            progress(f"Cached {len(rows):,} official Pipedrive KB articles")
    return rows


async def search_zoho_kb_and_community(query: str, limit: int = 6) -> dict:
    """Live zero-auth search of official Zoho CRM KB (native-feature check) + Zoho Community (buyer pain pull)."""
    q = _clean(query)
    if not q:
        return {"query": "", "kb_articles": [], "community_threads": []}
    key = q.lower()
    hit = _VERIFY_MEMO.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]

    ua = {"User-Agent": "Mozilla/5.0 (compatible; opportunity-engine/10.0)"}
    kb_params = {"orgId": ZOHO_PORTAL_ORG_ID, "searchStr": f"{q} zoho crm", "limit": str(limit)}
    comm_params = {"orgId": ZOHO_PORTAL_ORG_ID, "searchStr": f"{q} zoho crm", "limit": str(limit)}

    kb_articles: list[dict] = []
    comm_threads: list[dict] = []

    async with httpx.AsyncClient(timeout=12, headers=ua, follow_redirects=True) as client:
        r_kb, r_comm = await asyncio.gather(
            client.get(ZOHO_KB_SEARCH_URL, params=kb_params),
            client.get(ZOHO_COMM_SEARCH_URL, params=comm_params),
            return_exceptions=True,
        )
        if isinstance(r_kb, httpx.Response) and r_kb.status_code == 200:
            try:
                for it in (r_kb.json().get("data") or [])[:limit]:
                    title = _clean(it.get("title"))
                    url = _clean(it.get("webUrl")) or (
                        f"https://help.zoho.com/portal/en/kb/articles/{it.get('permalink')}" if it.get("permalink") else ""
                    )
                    summ = _clean(re.sub(r"<[^>]+>", " ", it.get("summary") or ""))[:180]
                    if title:
                        kb_articles.append({"title": title, "url": url, "summary": summ})
            except Exception:
                pass

        if isinstance(r_comm, httpx.Response) and r_comm.status_code == 200:
            try:
                for it in (r_comm.json().get("data") or [])[:limit]:
                    subj = _clean(it.get("subject"))
                    perm = _clean(it.get("permalink"))
                    url = f"https://help.zoho.com/portal/en/community/topic/{perm}" if perm else "https://help.zoho.com/portal/en/community"
                    content = _clean(re.sub(r"<[^>]+>", " ", it.get("content") or ""))[:180]
                    if not subj:
                        continue
                    comm_threads.append({
                        "title": subj,
                        "url": url,
                        "comments": int(it.get("commentCount") or 0),
                        "likes": int(it.get("likeCount") or 0),
                        "views": int(it.get("viewCount") or 0),
                        "created": str(it.get("createdTime") or "")[:10],
                        "type": _clean(it.get("type") or "QUESTION"),
                        "workaround_cue": bool(_WORKAROUND_RE.search(f"{subj} {content}")),
                        "snippet": content,
                    })
            except Exception:
                pass

    comm_threads.sort(key=lambda t: (-(t["comments"] + t["likes"] * 2), -t["views"]))
    out = {"query": q, "kb_articles": kb_articles, "community_threads": comm_threads}
    _VERIFY_MEMO[key] = (time.time(), out)
    return out


HUBSPOT_DETAIL_V3_URL = (
    "https://app.hubspot.com/api/chirp-frontend-external/v1/gateway/"
    "com.hubspot.marketplace.listing.details.rpc.MarketplaceListingDetailsRpc/getListingDetailsV3"
)
_HS_PRICE_CACHE_FILE = os.path.join(DATA_DIR, "hubspot_pricing_cache.json.gz")
_HS_PRICE_MEMO: dict[str, dict] = {}


def _parse_hs_pricing_payload(val: dict) -> dict:
    plans = ((val.get("pricingPlans") or {}).get("value") or [])
    mo_vals: list[float] = []
    an_vals: list[float] = []
    ot_vals: list[float] = []
    models: set[str] = set()
    has_free = False
    for p in plans:
        pv = (p.get("value") or {}) if isinstance(p, dict) else {}
        ms = [m.get("value") for m in ((pv.get("pricingModel") or {}).get("value") or []) if isinstance(m, dict) and m.get("value")]
        for m in ms:
            models.add(str(m))
            if m == "FREE":
                has_free = True
        mc = (pv.get("pricingMonthlyCenticents") or {}).get("value")
        if mc:
            mo_vals.append(round(float(mc) / 10000.0, 2))
        ac = (pv.get("pricingAnnualCenticents") or {}).get("value")
        if ac:
            an_vals.append(round(float(ac) / 10000.0 / 12.0, 2))
        oc = (pv.get("pricingOneTimeCenticents") or {}).get("value")
        if oc:
            ot_vals.append(round(float(oc) / 10000.0, 2))

    rec_vals = mo_vals or an_vals
    min_mo = min(rec_vals) if rec_vals else None
    max_mo = max(rec_vals) if rec_vals else None
    min_ot = min(ot_vals) if ot_vals else None
    has_agency = bool((val.get("agencyPricingUrl") or {}).get("value"))

    if max_mo and max_mo > 0:
        tier = "FREEMIUM_PAID" if has_free else "PAID_RECURRING"
        label = f"${int(round(min_mo))}–${int(round(max_mo))}/mo" if int(round(min_mo)) != int(round(max_mo)) else f"${int(round(max_mo))}/mo"
    elif min_ot and min_ot > 0:
        tier = "PAID_ONE_TIME"
        label = f"${int(round(min_ot))} one-time"
    elif has_free and not models - {"FREE"}:
        tier = "FREE_ONLY"
        label = "FREE ONLY"
    elif "MONTHLY" in models or "ANNUAL" in models:
        tier = "FREEMIUM_PAID" if has_free else "PAID_RECURRING"
        label = "Paid (unlisted $)"
    else:
        tier = "FREE_OR_UNLISTED"
        label = "Free / Unlisted $"

    return {
        "tier": tier,
        "label": label,
        "has_free": has_free,
        "min_monthly_usd": min_mo,
        "max_monthly_usd": max_mo,
        "one_time_usd": min_ot,
        "has_agency_pricing": has_agency,
        "models": sorted(models),
    }


async def fetch_hubspot_pricing(slugs: list[str], ttl_days: float = 30.0, refresh: bool = False) -> dict[str, dict]:
    """Fetch exact HubSpot pricingPlans via getListingDetailsV3 for a small list of native micro-tools (30d disk cache)."""
    uniq = sorted({(s or "").strip() for s in slugs if (s or "").strip()})
    if not uniq:
        return {}

    os.makedirs(DATA_DIR, exist_ok=True)
    if not _HS_PRICE_MEMO and os.path.exists(_HS_PRICE_CACHE_FILE):
        try:
            with gzip.open(_HS_PRICE_CACHE_FILE, "rt", encoding="utf-8") as f:
                _HS_PRICE_MEMO.update(json.load(f))
        except Exception:
            pass

    now = time.time()
    missing = [
        s for s in uniq
        if refresh or s not in _HS_PRICE_MEMO or (now - float(_HS_PRICE_MEMO[s].get("_ts", 0))) > ttl_days * 86400
    ]

    if missing:
        sem = asyncio.Semaphore(8)
        ua = {"User-Agent": "Mozilla/5.0 (compatible; opportunity-engine/10.1)", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=15, headers=ua) as client:
            async def one(slug: str):
                async with sem:
                    try:
                        r = await client.post(HUBSPOT_DETAIL_V3_URL, json={"slug": slug, "language": "en"})
                        if r.status_code == 200:
                            val = (((r.json().get("data") or {}).get("listing") or {}).get("value") or {})
                            parsed = _parse_hs_pricing_payload(val)
                            parsed["_ts"] = now
                            _HS_PRICE_MEMO[slug] = parsed
                    except Exception:
                        pass

            await asyncio.gather(*[one(s) for s in missing])

        try:
            with gzip.open(_HS_PRICE_CACHE_FILE, "wt", encoding="utf-8") as f:
                json.dump(_HS_PRICE_MEMO, f)
        except Exception:
            pass

    return {s: {k: v for k, v in _HS_PRICE_MEMO[s].items() if k != "_ts"} for s in uniq if s in _HS_PRICE_MEMO}


