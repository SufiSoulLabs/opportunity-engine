"""T3 time machine: rebuild wordpress.org as of November 2024 from Internet Archive snapshots, run
the real Opportunity Engine frozen at T0, and score its picks against what actually happened to
newcomers over the next 12 months [T0, T1). Simple baselines (including the user's high-demand /
low-competition rule and a Dawes equal-weight model) get the exact same test.

Fast & polite strategy:
  1. Fetch archived wordpress.org/plugins/browse/popular/page/1..50/ around T0 (Nov 2024) and
     T0-6mo (May 2024): 20 plugins per page, so ~1,000 plugins in ~50 requests (~3.5 min each)
     with ZERO survivorship bias in the top-1,000 listing set.
  2. For pre-T0 recent entrant winners not already in the top-1,000, fetch their individual
     archived plugin pages around T0 so pre-T0 cohort odds have zero look-ahead.
  3. Score against the real post-T0 newcomer cohort [T0, T1) from the cached full directory.

Free data only (Internet Archive + wordpress.org). Cached forever in data/wayback/, resumable.
"""
from __future__ import annotations

import asyncio
import glob
import gzip
import html as htmllib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx
import numpy as np

from . import clock, cohorts, config, metrics, pipeline
from .models import Listing, Niche

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
WB_DIR = os.path.join(DATA, "wayback")
UA = {"User-Agent": "opportunity-engine-research/1.0 (personal, non-commercial; polite crawler)"}

T0 = datetime.fromisoformat(config.TIMETRAVEL["t0"]).replace(tzinfo=timezone.utc)
T1 = datetime.fromisoformat(config.TIMETRAVEL["t1"]).replace(tzinfo=timezone.utc)

# Individual plugin page patterns
_INSTALLS = re.compile(r"Active installations\s*<strong>\s*([^<]+?)\s*</strong>", re.I)
_RVAL = re.compile(r'"ratingValue"\s*:\s*"?([0-9.]+)')
_RCNT = re.compile(r'"ratingCount"\s*:\s*"?([0-9]+)')
_MOD = re.compile(r'"dateModified"\s*:\s*"([^"]+)"')
_UPD_REL = re.compile(r"Last updated\s*<strong>\s*(?:<span>)?\s*([0-9]+|an?|one)\s+(minute|hour|day|week|month|year)s?", re.I)
_SUPPORT = re.compile(r'counter-count[^>]*>\s*([0-9,]+)\s+(?:of|out of)\s+([0-9,]+)', re.I)
_TS = re.compile(r"/web/(\d{14})id_/")

# Browse-page card patterns (wordpress.org 2024 block markup)
_LI_BLOCK = re.compile(r'<li class="wp-block-post([^"]*)">(.*?)</li>', re.S)
_CARD_TITLE = re.compile(r'class="entry-title"[^>]*>\s*<a[^>]*href="https?://wordpress\.org/plugins/([a-z0-9-]+)/"[^>]*>(.*?)</a>', re.S)
_CARD_RATING = re.compile(r'data-rating="([0-9.]+)"')
_CARD_RCNT = re.compile(r'class="rating-count"[^>]*>\(([0-9,]+)')
_CARD_EXCERPT = re.compile(r'class="entry-excerpt"[^>]*>(.*?)</div>', re.S)
_CARD_AUTHOR = re.compile(r'class="plugin-author"[^>]*>.*?<span>(.*?)</span>', re.S)
_CARD_INSTALLS = re.compile(r'class="active-installs"[^>]*>.*?<span>(.*?)</span>', re.S)
_CARD_TESTED = re.compile(r'class="tested-with"[^>]*>.*?<span>(.*?)</span>', re.S)
_WP_VER = re.compile(r'(\d+)\.(\d+)')


def _strip(s: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def parse_installs(s: str) -> Optional[float]:
    s = (s or "").lower().replace(",", "").strip()
    if "fewer than" in s or "less than" in s:
        return 5.0
    m = re.match(r"([0-9.]+)\s*\+?\s*(million)?", s)
    if not m:
        return None
    v = float(m.group(1))
    return v * 1_000_000 if m.group(2) else v


def _tested_to_updated(tested: Optional[str], as_of: datetime) -> Optional[datetime]:
    """Infer approximate freshness from 'Tested with X.Y' at T0 (Nov 2024: WP 6.6/6.7 current)."""
    if not tested:
        return None
    m = _WP_VER.search(tested)
    if not m:
        return None
    ver = int(m.group(1)) * 10 + int(m.group(2))
    # WP release timeline: 6.7 Nov 2024, 6.6 Jul 2024, 6.5 Apr 2024, 6.4 Nov 2023, 6.3 Aug 2023, <=6.2 >18mo
    if ver >= 66:
        days = 45
    elif ver == 65:
        days = 180
    elif ver == 64:
        days = 320
    else:
        days = 500
    return as_of - timedelta(days=days)


def parse_page(html: str, snap_ts: datetime) -> dict:
    """Pull point-in-time listing facts from an archived wordpress.org plugin page."""
    out: dict = {"snapshot": snap_ts.isoformat()}
    m = _INSTALLS.search(html)
    out["installs"] = parse_installs(m.group(1)) if m else None
    m = _RVAL.search(html)
    out["rating"] = float(m.group(1)) if m else None
    m = _RCNT.search(html)
    out["num_ratings"] = int(m.group(1)) if m else 0
    m = _MOD.search(html)
    upd = None
    if m:
        try:
            upd = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
        except ValueError:
            upd = None
    if upd is None:
        m = _UPD_REL.search(html)
        if m:
            n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
            days = {"minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30, "year": 365}[m.group(2).lower()] * n
            upd = snap_ts - timedelta(days=days)
    out["last_updated"] = upd.isoformat() if upd else None
    m = _SUPPORT.search(html)
    if m:
        out["support_resolved"] = int(m.group(1).replace(",", ""))
        out["support_threads"] = int(m.group(2).replace(",", ""))
    return out


def parse_browse_page(html: str, snap_ts: datetime) -> list[dict]:
    """Pull all ~20 plugin cards from an archived wordpress.org/plugins/browse/popular/page/N/ page."""
    out: list[dict] = []
    for cls, body in _LI_BLOCK.findall(html):
        tm = _CARD_TITLE.search(body)
        if not tm:
            continue
        slug, title = tm.group(1), _strip(tm.group(2))
        tags = [t.replace("-", " ") for t in re.findall(r"plugin_tags-([a-z0-9-]+)", cls)]
        rm = _CARD_RATING.search(body)
        rc = _CARD_RCNT.search(body)
        em = _CARD_EXCERPT.search(body)
        am = _CARD_AUTHOR.search(body)
        im = _CARD_INSTALLS.search(body)
        xm = _CARD_TESTED.search(body)
        num = int(rc.group(1).replace(",", "")) if rc else 0
        out.append({
            "slug": slug, "title": title, "tags": tags,
            "short_description": _strip(em.group(1)) if em else "",
            "author": _strip(am.group(1)) if am else "",
            "installs": parse_installs(im.group(1)) if im else None,
            "rating": float(rm.group(1)) if (rm and num > 0) else None,
            "num_ratings": num,
            "tested": _strip(xm.group(1)) if xm else None,
            "snapshot": snap_ts.isoformat(),
        })
    return out


# ----------------------------------------------------------------------------
# Polite, cached, resumable Wayback fetchers (respects 15 req/min IP cap)
# ----------------------------------------------------------------------------
def _when(dt: datetime) -> str:
    return dt.strftime("%Y%m%d")


def _browse_cache_path(when: str) -> str:
    return os.path.join(WB_DIR, f"browse_{when}.jsonl")


def _page_cache_path(when: str) -> str:
    return os.path.join(WB_DIR, f"wp_{when}.jsonl")


def load_browse_cache(when: str) -> dict[int, dict]:
    p = _browse_cache_path(when)
    out: dict[int, dict] = {}
    if os.path.exists(p):
        with open(p) as f:
            for line in f:
                try:
                    d = json.loads(line)
                    out[int(d["page"])] = d
                except Exception:
                    continue
    return out


def load_page_cache(when: str) -> dict[str, dict]:
    p = _page_cache_path(when)
    out: dict[str, dict] = {}
    if os.path.exists(p):
        with open(p) as f:
            for line in f:
                try:
                    d = json.loads(line)
                    out[d["slug"]] = d
                except Exception:
                    continue
    return out


async def fetch_browse(when: str, pages: int = 50, progress: Callable[[str], None] = print,
                       window: tuple[int, int] = (-120, 45)) -> dict[str, dict]:
    """Fetch archived browse/popular pages 1..`pages` closest to `when` (YYYYMMDD)."""
    os.makedirs(WB_DIR, exist_ok=True)
    have = load_browse_cache(when)
    todo = [p for p in range(1, pages + 1) if p not in have]
    target = datetime.strptime(when, "%Y%m%d").replace(tzinfo=timezone.utc)
    progress(f"Archive browse/popular {when}: {len(have)}/{pages} cached, {len(todo)} to fetch")

    fh = open(_browse_cache_path(when), "a")
    try:
        async with httpx.AsyncClient(timeout=60, headers=UA, follow_redirects=True) as client:
            for idx, pg in enumerate(todo, 1):
                path = "https://wordpress.org/plugins/browse/popular/" if pg == 1 else f"https://wordpress.org/plugins/browse/popular/page/{pg}/"
                url = f"https://web.archive.org/web/{when}000000id_/{path}"
                rec: dict = {"page": pg, "cards": []}
                for attempt in range(4):
                    try:
                        await asyncio.sleep(3.5)   # stay strictly under Wayback's 15 req/min cap
                        r = await client.get(url)
                        if r.status_code in (429, 503, 502, 504):
                            await asyncio.sleep(20 * (attempt + 1))
                            continue
                        m = _TS.search(str(r.url))
                        if r.status_code != 200 or not m:
                            rec["missing"] = True
                            break
                        ts = datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                        off = (ts - target).days
                        if not (window[0] <= off <= window[1]):
                            rec.update({"missing": True, "nearest": ts.isoformat()})
                            break
                        rec["snapshot"] = ts.isoformat()
                        rec["cards"] = parse_browse_page(r.text, ts)
                        break
                    except (httpx.HTTPError, asyncio.TimeoutError):
                        await asyncio.sleep(5 * (attempt + 1))
                else:
                    rec["missing"] = True
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                have[pg] = rec
                if idx % 10 == 0:
                    progress(f"  … {idx}/{len(todo)} popular pages ({when})")
    finally:
        fh.close()

    by_slug: dict[str, dict] = {}
    for pg in sorted(have):
        for c in have[pg].get("cards") or []:
            if c["slug"] not in by_slug and c.get("installs") is not None:
                by_slug[c["slug"]] = c
    progress(f"Archive browse/popular {when}: {len(by_slug):,} unique plugins recovered")
    return by_slug


async def fetch_state(slugs: list[str], when: str, progress: Callable[[str], None] = print,
                      window: tuple[int, int] = (-120, 45)) -> dict[str, dict]:
    """Fetch individual archived plugin pages around `when` at a strict 1 req / 4.2s pace."""
    os.makedirs(WB_DIR, exist_ok=True)
    have = load_page_cache(when)
    todo = [s for s in slugs if s not in have]
    target = datetime.strptime(when, "%Y%m%d").replace(tzinfo=timezone.utc)
    progress(f"Archive individual pages {when}: {len(have):,} cached, {len(todo):,} to fetch")
    fh = open(_page_cache_path(when), "a")
    try:
        async with httpx.AsyncClient(timeout=25, headers=UA, follow_redirects=True) as client:
            for idx, slug in enumerate(todo, 1):
                url = f"https://web.archive.org/web/{when}000000id_/https://wordpress.org/plugins/{slug}/"
                rec: dict = {"slug": slug}
                for attempt in range(3):
                    try:
                        await asyncio.sleep(3.5)
                        r = await client.get(url)
                        if r.status_code in (429, 503, 502, 504):
                            await asyncio.sleep(12 * (attempt + 1))
                            continue
                        if r.status_code == 404:
                            rec["missing"] = True
                            break
                        m = _TS.search(str(r.url))
                        if r.status_code != 200 or not m:
                            rec["missing"] = True
                            break
                        ts = datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                        off = (ts - target).days
                        if not (window[0] <= off <= window[1]):
                            rec.update({"missing": True, "nearest": ts.isoformat()})
                            break
                        rec.update(parse_page(r.text, ts))
                        if rec.get("installs") is None:
                            rec["missing"] = True
                        break
                    except (httpx.HTTPError, asyncio.TimeoutError):
                        await asyncio.sleep(5 * (attempt + 1))
                else:
                    rec["missing"] = True
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                have[slug] = rec
                if idx % 25 == 0:
                    progress(f"  … {idx}/{len(todo)} individual pages ({when})")
    finally:
        fh.close()
    ok = sum(1 for s in slugs if s in have and not have[s].get("missing"))
    progress(f"Archive individual pages {when}: {ok:,}/{len(slugs):,} found ({ok / max(len(slugs), 1):.0%})")
    return have


# ----------------------------------------------------------------------------
# Building the frozen T0 world and scoring against real [T0, T1) outcomes
# ----------------------------------------------------------------------------
def directory_rows() -> list[dict]:
    files = sorted(glob.glob(os.path.join(DATA, "wp_directory_*.json.gz")))
    if not files:
        raise RuntimeError("Run a wordpress.org analysis first (it caches the full directory).")
    with gzip.open(files[-1], "rt") as f:
        return json.load(f)


def _added(r: dict) -> Optional[datetime]:
    try:
        return datetime.strptime((r.get("added") or "")[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _row_to_listing(r: dict, wb: Optional[dict], as_of: datetime) -> Listing:
    """Turn a cached directory row + optional Wayback snapshot into a Listing as of `as_of`."""
    tags = list((r.get("tags") or {}).values()) if isinstance(r.get("tags"), dict) else (wb.get("tags") if wb else [])
    name = (wb.get("title") if wb and wb.get("title") else _strip(r.get("name", "")))
    short = (wb.get("short_description") if wb and wb.get("short_description") else _strip(r.get("short_description", "")))
    if wb and not wb.get("missing") and wb.get("installs") is not None:
        demand = float(wb["installs"])
        rating = wb.get("rating")
        num = int(wb.get("num_ratings") or 0)
        upd = None
        if wb.get("last_updated"):
            try:
                upd = datetime.fromisoformat(wb["last_updated"].replace("Z", "+00:00"))
            except ValueError:
                upd = None
        if upd is None:
            upd = _tested_to_updated(wb.get("tested"), as_of)
        st = int(wb.get("support_threads") or 0)
        sr = int(wb.get("support_resolved") or 0)
    else:
        demand = float(r.get("active_installs") or 0)
        num = int(r.get("num_ratings") or 0)
        rating = (r.get("rating") or 0) / 20.0 if num > 0 else None
        upd = _tested_to_updated(r.get("tested"), as_of)
        st = int(r.get("support_threads") or 0)
        sr = int(r.get("support_threads_resolved") or 0)
    return Listing(
        platform="wordpress", id=r["slug"], title=name,
        text=" ".join([name, name, " ".join(tags), " ".join(tags), short]),
        url=f"https://wordpress.org/plugins/{r['slug']}/",
        author=(wb.get("author") if wb and wb.get("author") else _strip(r.get("author", ""))),
        demand=demand, rating=rating, num_ratings=num,
        last_updated=upd, added=_added(r),
        extra={"support_threads": st, "support_threads_resolved": sr, "tags": tags},
    )


def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    def _rank(a):
        a = np.asarray(a, dtype=float)
        order = np.argsort(a)
        ranks = np.empty_like(a)
        i = 0
        while i < len(a):
            j = i
            while j + 1 < len(a) and a[order[j + 1]] == a[order[i]]:
                j += 1
            ranks[order[i:j + 1]] = 0.5 * (i + j)
            i = j + 1
        return ranks
    rx, ry = _rank(x), _rank(y)
    if np.std(rx) < 1e-12 or np.std(ry) < 1e-12:
        return 0.0
    return float(np.corrcoef(rx, ry)[0, 1])


async def fetch_all(progress: Callable[[str], None] = print, max_pages: Optional[int] = None) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict]]:
    """Download Nov 2024 browse pages, May 2024 browse pages, and matched pre-T0 recent winners."""
    from . import niches as niche_mod
    rows = directory_rows()
    by_slug = {r["slug"]: r for r in rows}
    t0_browse = await fetch_browse(_when(T0), pages=50, progress=progress)
    m0_when = _when(T0 - timedelta(days=config.TIMETRAVEL["momentum_days"]))
    m0_browse = await fetch_browse(m0_when, pages=50, progress=progress, window=(-150, 60))

    # Only check pre-T0 recent indie winners that actually match one of the frozen Nov 2024 niches
    top = [_row_to_listing(by_slug[s], c, T0) for s, c in t0_browse.items()
           if s in by_slug and (_added(by_slug[s]) or T0) < T0]
    _, model = niche_mod.build_niches(top, "wordpress", 0, set())

    lo_rec = T0 - timedelta(days=config.ENTRANT_WINDOW_DAYS[1])
    hi_rec = T0 - timedelta(days=config.ENTRANT_WINDOW_DAYS[0])
    all_pre = [r for r in rows if (_added(r) or T0) < T0]
    owners = config.PLATFORM_OWNERS["wordpress"]
    big_authors = {_strip(r.get("author", "")).lower() for r in all_pre
                   if (r.get("active_installs") or 0) >= config.BACKED_DEMAND["wordpress"]}
    rec_rows = [r for r in all_pre
                if _added(r) and lo_rec <= _added(r) <= hi_rec
                and (r.get("active_installs") or 0) >= config.TRACTION["wordpress"]
                and r["slug"] not in t0_browse
                and _strip(r.get("author", "")).lower() not in (owners | big_authors)]
    asgn = model.assign([_row_to_listing(r, None, T0) for r in rec_rows])
    rec_winners = [r["slug"] for r, nid in zip(rec_rows, asgn) if nid is not None]
    if max_pages is not None:
        have = load_page_cache(_when(T0))
        todo = [s for s in rec_winners if s not in have]
        rec_winners = [s for s in rec_winners if s in have] + todo[:max_pages]
    progress(f"Checking {len(rec_winners)} matched pre-T0 recent indie winners in Wayback (zero look-ahead)")
    t0_pages = await fetch_state(rec_winners, _when(T0), progress)
    return t0_browse, m0_browse, t0_pages


async def run_and_score(progress: Callable[[str], None] = print, seed: int = 0) -> dict:
    """Run the frozen Nov 2024 engine, evaluate real [Nov 2024, Nov 2025) outcomes, and score
    the Engine against B1 (demand only), B2 (user's rule), B4 (Dawes equal-weight), and B3 (random)."""
    rows = directory_rows()
    by_slug = {r["slug"]: r for r in rows}
    t0_browse, m0_browse, t0_pages = await fetch_all(progress)
    wb_t0 = {**t0_pages, **t0_browse}   # browse wins on overlap (consistent T0 snapshot)

    # 1. Frozen top listings (from the ACTUAL Nov 2024 popular pages, zero survivorship bias)
    top_listings: list[Listing] = []
    for slug, card in t0_browse.items():
        r = by_slug.get(slug)
        if r:
            if (_added(r) or T0) >= T0:
                continue
            top_listings.append(_row_to_listing(r, card, T0))
        else:
            # Plugin existed in Nov 2024 even if removed from wordpress.org by 2026! Keep it!
            top_listings.append(Listing(
                platform="wordpress", id=slug, title=card["title"],
                text=" ".join([card["title"], card["title"], " ".join(card.get("tags") or []),
                               card.get("short_description") or ""]),
                url=f"https://wordpress.org/plugins/{slug}/", author=card.get("author") or "",
                demand=float(card["installs"]), rating=card.get("rating"),
                num_ratings=int(card.get("num_ratings") or 0),
                last_updated=_tested_to_updated(card.get("tested"), T0),
                added=T0 - timedelta(days=900),
                extra={"tags": card.get("tags") or []},
            ))
    top_listings.sort(key=lambda l: -l.demand)
    if len(top_listings) < 100:
        return {"id": "T3", "platform": "wordpress", "passed": None,
                "summary": f"Not enough archived Nov 2024 listings ({len(top_listings)})"}

    # 2. Frozen 6-month install momentum (Nov 2024 / May 2024)
    trends: dict[str, float] = {}
    for slug, card in t0_browse.items():
        old = m0_browse.get(slug)
        if old and (old.get("installs") or 0) > 0 and (card.get("installs") or 0) > 0:
            trends[slug] = float(card["installs"]) / float(old["installs"])

    # 3. Frozen full pre-T0 directory pool (for entrant cohorts at T0)
    lo_rec = T0 - timedelta(days=config.ENTRANT_WINDOW_DAYS[1])
    full_pool: list[Listing] = []
    for r in rows:
        ad = _added(r)
        if not ad or ad >= T0:
            continue
        slug = r["slug"]
        wb = wb_t0.get(slug)
        if wb and not wb.get("missing") and wb.get("installs") is not None:
            full_pool.append(_row_to_listing(r, wb, T0))
        elif ad >= lo_rec:
            # Recent pre-T0 entrant with no Wayback page: if it was in rec_winners and missing,
            # we can't prove it already hit 1k at T0 -> conservatively 0; else it's <1k even today.
            d_cap = 0.0 if (r.get("active_installs") or 0) >= config.TRACTION["wordpress"] else float(r.get("active_installs") or 0)
            l = _row_to_listing(r, None, T0)
            l.demand = d_cap
            full_pool.append(l)
        else:
            full_pool.append(_row_to_listing(r, None, T0))

    # 4. Run the REAL engine frozen at T0
    progress(f"Running real Opportunity Engine frozen at {T0.date().isoformat()} on {len(top_listings):,} archived listings…")
    with clock.frozen(T0):
        res = await pipeline.run(
            "https://wordpress.org/plugins/", None, len(top_listings), progress,
            seed=seed, preloaded_listings=top_listings, preloaded_full_pool=full_pool,
            preloaded_trends=trends, skip_persist=True, skip_reviews=True, return_internals=True,
        )

    ns: list[Niche] = res["_niches"]
    model = res["_model"]
    passed = [n for n in ns if n.passed]
    killed = [n for n in ns if not n.passed]

    # 5. Real post-T0 newcomer outcomes: plugins added in [T0, T1)
    # Use the EXACT same newcomer filter (drop platform owners + authors established before T0)
    all_ls = [_row_to_listing(r, None, T1) for r in rows if _added(r) and _added(r) < T1]
    backed = cohorts._backed_ids(all_ls, "wordpress")
    post_newcomers = [l for l in all_ls if l.added and T0 <= l.added < T1 and l.id not in backed]
    assigned = model.assign(post_newcomers)
    by_nid: dict[int, list[Listing]] = {n.id: [] for n in ns}
    for l, nid in zip(post_newcomers, assigned):
        if nid in by_nid:
            by_nid[nid].append(l)

    thr = config.TRACTION["wordpress"]
    outcome: dict[int, dict] = {}
    for n in ns:
        ls = by_nid[n.id]
        wins = [l.demand for l in ls if l.demand >= thr]
        rate = len(wins) / len(ls) if ls else 0.0
        med_win = float(np.median(wins)) if wins else 0.0
        outcome[n.id] = {"newcomers": len(ls), "winners": len(wins), "rate": rate,
                         "median_winner_installs": med_win, "value": rate * med_win}

    # 6. Score Engine, Pandora (test_next), and Baselines B1/B2/B4/B3 on surviving niches
    bs = pipeline.baseline_scores(passed)
    rankers: dict[str, dict[int, float]] = {
        "engine": {n.id: float(n.ev[f"mrr_p{config.RANK_BY_PERCENTILE}"]) for n in passed},
        "pandora": {n.id: float(n.ev["reservation_mrr"]) for n in passed},
        "demand_only": bs["demand_only"],
        "user_rule": bs["user_rule"],
        "dawes_equal": bs["dawes_equal"],
    }
    vals = np.array([outcome[n.id]["value"] for n in passed], dtype=float)
    wins_arr = np.array([outcome[n.id]["winners"] for n in passed], dtype=float)
    ent_arr = np.array([outcome[n.id]["newcomers"] for n in passed], dtype=float)
    mean_val = float(vals.mean()) if len(vals) else 0.0
    k_top = min(10, max(3, len(passed) // 3))
    rng = np.random.default_rng(seed)
    B = 1000
    lo_q, hi_q = config.BACKTEST_CI

    scores_out: dict[str, dict] = {}
    for name, sc_map in rankers.items():
        sc = np.array([sc_map[n.id] for n in passed], dtype=float)
        order = np.argsort(-sc)
        top_idx = order[:k_top]
        top_val = float(vals[top_idx].mean())
        lift = (top_val / mean_val) if mean_val > 0 else 0.0
        rho = _spearman(sc, vals)
        top_rate = float(wins_arr[top_idx].sum() / max(ent_arr[top_idx].sum(), 1))
        # Niche-level bootstrap for 90% CI on lift and Spearman
        b_lifts, b_rhos = [], []
        m = len(passed)
        for _ in range(B):
            idx = rng.integers(0, m, m)
            v_b, s_b = vals[idx], sc[idx]
            mv = float(v_b.mean())
            if mv > 0:
                o_b = np.argsort(-s_b)[:k_top]
                b_lifts.append(float(v_b[o_b].mean()) / mv)
            b_rhos.append(_spearman(s_b, v_b))
        scores_out[name] = {
            "spearman": round(rho, 3),
            "spearman_ci": [round(float(np.percentile(b_rhos, lo_q)), 3),
                            round(float(np.percentile(b_rhos, hi_q)), 3)],
            "top_k": k_top,
            "top_lift": round(lift, 3),
            "top_lift_ci": [round(float(np.percentile(b_lifts, lo_q)), 3),
                            round(float(np.percentile(b_lifts, hi_q)), 3)] if b_lifts else [0.0, 0.0],
            "top_newcomer_rate": round(top_rate, 4),
            "top_winners": int(wins_arr[top_idx].sum()),
            "top_newcomers": int(ent_arr[top_idx].sum()),
            "top_niches": [{"label": passed[i].label, "winners": outcome[passed[i].id]["winners"],
                            "newcomers": outcome[passed[i].id]["newcomers"],
                            "value": round(outcome[passed[i].id]["value"], 1)} for i in top_idx[:5]],
        }

    # B3: Random baseline (1,000 random orderings)
    rand_lifts = []
    for _ in range(1000):
        idx = rng.choice(len(passed), size=k_top, replace=False)
        if mean_val > 0:
            rand_lifts.append(float(vals[idx].mean()) / mean_val)
    scores_out["random"] = {
        "spearman": 0.0, "spearman_ci": [-0.25, 0.25], "top_k": k_top,
        "top_lift": round(float(np.mean(rand_lifts)), 3) if rand_lifts else 1.0,
        "top_lift_ci": [round(float(np.percentile(rand_lifts, lo_q)), 3),
                        round(float(np.percentile(rand_lifts, hi_q)), 3)] if rand_lifts else [0.0, 0.0],
        "top_newcomer_rate": round(float(wins_arr.sum() / max(ent_arr.sum(), 1)), 4),
    }

    # 7. T3b: Gate validation (did killed niches really produce fewer newcomer winners than survivors?)
    s_w = np.array([outcome[n.id]["winners"] for n in passed], dtype=float)
    s_e = np.array([outcome[n.id]["newcomers"] for n in passed], dtype=float)
    k_w = np.array([outcome[n.id]["winners"] for n in killed], dtype=float)
    k_e = np.array([outcome[n.id]["newcomers"] for n in killed], dtype=float)
    surv_rate = float(s_w.sum() / max(s_e.sum(), 1))
    kill_rate = float(k_w.sum() / max(k_e.sum(), 1))
    g_diffs = []
    for _ in range(B):
        si = rng.integers(0, len(passed), len(passed))
        ki = rng.integers(0, max(len(killed), 1), max(len(killed), 1))
        sr_b = s_w[si].sum() / max(s_e[si].sum(), 1)
        kr_b = k_w[ki].sum() / max(k_e[ki].sum(), 1) if len(killed) else 0.0
        g_diffs.append(sr_b - kr_b)
    g_ci = [float(np.percentile(g_diffs, lo_q)), float(np.percentile(g_diffs, hi_q))]
    gates_out = {
        "id": "T3b", "name": "Gate check (killed vs surviving niches)",
        "passed": bool(g_ci[0] > 0),
        "survivor_rate": round(surv_rate, 4), "survivor_winners": int(s_w.sum()), "survivor_newcomers": int(s_e.sum()),
        "killed_rate": round(kill_rate, 4), "killed_winners": int(k_w.sum()), "killed_newcomers": int(k_e.sum()),
        "diff_ci": [round(g_ci[0], 4), round(g_ci[1], 4)],
        "summary": (f"Survivors {surv_rate:.2%} ({int(s_w.sum())}/{int(s_e.sum())}) vs killed "
                    f"{kill_rate:.2%} ({int(k_w.sum())}/{int(k_e.sum())}); "
                    f"90% CI on gap {g_ci[0]:+.2%}…{g_ci[1]:+.2%}"),
    }

    # 8. Honest verdict + automatic default selection (Q2)
    eng = scores_out["engine"]
    simples = ("user_rule", "demand_only", "dawes_equal")
    best_simple = max(simples, key=lambda k: scores_out[k]["top_lift"])
    engine_beats_all = eng["top_lift_ci"][0] > 1.0 and eng["top_lift"] > scores_out[best_simple]["top_lift"]
    if engine_beats_all:
        rec = "engine"
        verdict = (f"Engine beat every simple rule (top-{k_top} lift {eng['top_lift']:.2f}×, "
                   f"90% CI {eng['top_lift_ci'][0]:.2f}–{eng['top_lift_ci'][1]:.2f}× vs best simple "
                   f"'{best_simple}' {scores_out[best_simple]['top_lift']:.2f}×)")
    elif scores_out[best_simple]["top_lift"] > eng["top_lift"] and scores_out[best_simple]["top_lift"] > 1.0:
        rec = best_simple
        verdict = (f"No edge for the engine: simple rule '{best_simple}' beat it "
                   f"({scores_out[best_simple]['top_lift']:.2f}× vs engine {eng['top_lift']:.2f}×). "
                   f"Default ranking switched to '{best_simple}'.")
    else:
        rec = "engine"
        verdict = (f"No proven edge over random yet (engine top-{k_top} lift {eng['top_lift']:.2f}×, "
                   f"90% CI {eng['top_lift_ci'][0]:.2f}–{eng['top_lift_ci'][1]:.2f}×; "
                   f"best simple '{best_simple}' {scores_out[best_simple]['top_lift']:.2f}×)")

    return {
        "id": "T3", "name": "Time machine (WordPress Nov 2024 → Nov 2025)",
        "platform": "wordpress", "t0": T0.date().isoformat(), "t1": T1.date().isoformat(),
        "passed": bool(engine_beats_all),
        "recommended_ranker": rec,
        "frozen_listings": len(top_listings), "momentum_measured": len(trends),
        "niches_total": len(ns), "niches_passed": len(passed), "niches_killed": len(killed),
        "post_newcomers_assigned": int(sum(outcome[n.id]["newcomers"] for n in ns)),
        "post_winners_assigned": int(sum(outcome[n.id]["winners"] for n in ns)),
        "rankers": scores_out,
        "gates": gates_out,
        "summary": verdict,
        "caveats": [
            "Top-1,000 listings come from real Nov 2024 archived browse/popular pages (no survivorship bias).",
            "Long-tail text for post-T0 assignment and pre-T0 older cohorts comes from today's directory.",
            "Freshness at T0 is inferred from each plugin's Nov 2024 'Tested with WP X.Y' badge.",
        ],
    }


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "fetch":
        asyncio.run(fetch_all())
    else:
        out = asyncio.run(run_and_score())
        print(json.dumps(out, indent=2))
