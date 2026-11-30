"""Entrant cohorts: who tried to enter each niche recently, and who broke through.

This replaces the old *assumed* entrant capture with *measured* base rates.

Survivorship fix: the main ingest only sees the top listings. Here we load the whole
platform (wordpress.org: all ~80k plugins; Apify: all ~120k actors), including failed
entrants with ~0 installs/users, and assign each one to a niche with the same fitted
text model. (Search endpoints are capped and popularity-sorted, so they can't be used.)
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone
from typing import Callable, Optional

from . import config
from .adapters import apify, wordpress
from .models import Listing, Niche
from .niches import NicheModel


def _age_days(l: Listing) -> Optional[int]:
    return (datetime.now(timezone.utc) - l.added).days if l.added else None


def _parse_iso(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


# ----------------------------------------------------------------------------
# Cohort stats: age-standardised observed / expected (like an SMR in epidemiology)
# ----------------------------------------------------------------------------
# A plugin added 3 months ago has had far less time to reach traction than one added
# 2 years ago. Raw success rates would favour niches whose entrants happen to be older.
# So each entrant's *expected* success is the platform rate for its age bucket, and a
# niche is scored by O/E: observed successes vs. what an average niche would produce.

def _bucket_of(age: int, buckets) -> Optional[tuple[int, int]]:
    for b in buckets:
        if b[0] <= age < b[1]:
            return b
    return None


def _entrants(members: list[Listing], buckets) -> list[tuple[tuple[int, int], int]]:
    out = []
    for l in members:
        a = _age_days(l)
        b = _bucket_of(a, buckets) if a is not None else None
        if b:
            out.append((b, l))
    return out


def _bucket_rates(groups: list[list[tuple[tuple[int, int], Listing]]], thr: float, buckets,
                  w: dict[str, float]) -> dict:
    tot = {b: [0.0, 0.0] for b in buckets}
    for g in groups:
        for b, l in g:
            tot[b][0] += w.get(l.id, 1.0)
            tot[b][1] += w.get(l.id, 1.0) * (l.demand >= thr)
    return {b: (s + 0.5) / (n + 1) for b, (n, s) in tot.items()}


def _oe(ent, rates, thr, w: dict[str, float]) -> tuple[float, float, list[tuple[float, int]]]:
    """Observed and expected successes. `w` = inverse sampling probability (Apify sample)."""
    obs = sum(w.get(l.id, 1.0) for _, l in ent if l.demand >= thr)
    exp = sum(w.get(l.id, 1.0) * rates[b] for b, l in ent)
    per = [(rates[b], int(l.demand >= thr)) for b, l in ent]
    return obs, exp, per


def _backed_ids(listings: list[Listing], platform: str) -> set[str]:
    """Listings whose author is the platform owner, or already had a *different* established
    listing (>= BACKED_DEMAND) added before this one."""
    owners = config.PLATFORM_OWNERS.get(platform, set())
    bar = config.BACKED_DEMAND[platform]
    by_author: dict[str, list[Listing]] = {}
    seen: set[str] = set()
    for l in listings:
        if l.id in seen:
            continue
        seen.add(l.id)
        by_author.setdefault((l.author or "").strip().lower(), []).append(l)
    out: set[str] = set()
    for a, ls in by_author.items():
        if not a:
            continue
        if a in owners:
            out |= {l.id for l in ls}
            continue
        est = [l.added for l in ls if l.demand >= bar and l.added]
        if not est:
            continue
        for l in ls:
            if l.added and any(d < l.added for d in est):
                out.add(l.id)
    return out


def ratio(obs: float, exp: float, k: float) -> float:
    """Posterior mean of the niche's success-rate multiplier under a Gamma(k, k) prior (mean 1)."""
    return (obs + k) / (exp + k)


async def build(niches: list[Niche], model: NicheModel, platform: str,
                progress: Callable[[str], None]) -> dict:
    """Mutates niche.metrics['cohort'] for every niche passed in. Returns platform-level stats."""
    if not niches:
        return {}
    by_id = {n.id: n for n in niches}
    if platform == "wordpress":
        raw = await wordpress.full_directory(progress)
    else:
        raw = await apify.full_store(progress)

    known = {l.id: n.id for n in niches for l in n.listings}
    pool: dict[str, Listing] = {}
    for l in raw:
        if l.id not in known and l.id not in pool:
            pool[l.id] = l
    extra = list(pool.values())
    assigned = await asyncio.to_thread(model.assign, extra)
    members: dict[int, dict[str, Listing]] = {n.id: {l.id: l for l in n.listings} for n in niches}
    kept = 0
    for l, nid in zip(extra, assigned):
        if nid in members:
            members[nid][l.id] = l
            kept += 1
    progress(f"Assigned {kept:,} long-tail listings to niches (rest didn't match any niche closely)")

    sampled_from: dict[int, int] = {}
    weight: dict[str, float] = {}   # inverse sampling probability, so forced top-10 can't inflate odds
    if platform == "apify":
        rng = random.Random(0)
        want: list[str] = []
        for nid, mem in members.items():
            ls = sorted(mem.values(), key=lambda l: -l.demand)
            top, rest = ls[:10], ls[10:]
            cap = config.COHORT_DETAIL_SAMPLE["apify"]
            picked = rng.sample(rest, cap - len(top)) if len(rest) > cap - len(top) else rest
            sample = top + picked
            for l in picked:
                weight[l.id] = len(rest) / max(len(picked), 1)
            sampled_from[nid] = len(ls)
            members[nid] = {l.id: l for l in sample}
            want += [l.id for l in sample]
        meta = await apify.actor_details(want, progress)
        for mem in members.values():
            for l in mem.values():
                cr, mo = meta.get(l.id, (None, None))
                l.added = _parse_iso(cr) or l.added
                l.last_updated = _parse_iso(mo) or l.last_updated

    thr = config.TRACTION[platform]
    RB, OB = config.RECENT_AGE_BUCKETS, config.OLD_AGE_BUCKETS
    # Newcomer odds only: drop entrants launched by the platform owner or by an author who
    # already had an established listing (they launch into an existing user base).
    backed = _backed_ids(raw + [l for n in niches for l in n.listings], platform)
    excluded = {nid: sum(1 for l in mem.values() if l.id in backed) for nid, mem in members.items()}
    indie = {nid: [l for l in mem.values() if l.id not in backed] for nid, mem in members.items()}
    rec_ent = {nid: _entrants(ls, RB) for nid, ls in indie.items()}
    old_ent = {nid: _entrants(ls, OB) for nid, ls in indie.items()}
    r_rates = _bucket_rates(list(rec_ent.values()), thr, RB, weight)
    o_rates = _bucket_rates(list(old_ent.values()), thr, OB, weight)
    p_ref = r_rates[RB[-1]]   # odds a new entrant reaches traction within ~1-2 years

    winners_all: list[float] = []
    n_rec = n_rec_s = n_old = n_old_s = 0
    for nid, mem in members.items():
        n = by_id[nid]
        O, E, per = _oe(rec_ent[nid], r_rates, thr, weight)
        Oo, Eo, _ = _oe(old_ent[nid], o_rates, thr, weight)
        win = sorted((l for _, l in rec_ent[nid] if l.demand >= thr), key=lambda l: -l.demand)
        winners_all += [w.demand for w in win]
        n_rec += len(rec_ent[nid]); n_rec_s += len(win)
        n_old += len(old_ent[nid]); n_old_s += sum(1 for _, l in old_ent[nid] if l.demand >= thr)
        est_ent = sum(weight.get(l.id, 1.0) for _, l in rec_ent[nid])
        n.metrics["cohort"] = {
            # entrants/successes are the raw sampled counts (shown in the UI);
            # obs/expected are sampling-weighted and drive the odds
            "entrants": len(rec_ent[nid]), "successes": len(win), "obs": O, "expected": E,
            "est_entrants": est_ent,
            "winners": [{"title": w.title, "url": w.url, "demand": w.demand,
                         "added": w.added.date().isoformat() if w.added else None,
                         "rating": w.rating} for w in win[:5]],
            "winner_demands": [w.demand for w in win],
            "old_entrants": len(old_ent[nid]), "old_successes": Oo, "old_expected": Eo,
            "population": len(mem), "sampled_from": sampled_from.get(nid),
            "backed_excluded": excluded[nid],
            "_recent": per,   # (age-expected p, outcome) per recent entrant, for the backtest
        }

    plat = {"p_ref": p_ref, "bucket_rates": {f"{a}-{b}d": r for (a, b), r in r_rates.items()},
            "entrants": n_rec, "successes": n_rec_s, "old_entrants": n_old, "old_successes": n_old_s,
            "backed_excluded": sum(excluded.values()),
            "winner_demands": winners_all}
    bt = backtest(niches)
    plat["backtest"] = bt
    k = bt["best_k"] if bt.get("status") == "ok" and bt["brier_skill"] > 0 else config.NO_SKILL_PRIOR
    plat["k"] = k
    for n in niches:
        c = n.metrics["cohort"]
        c["ratio"] = ratio(c["obs"], c["expected"], k)
        c["odds"] = min(0.95, p_ref * c["ratio"])
        c["rate_raw"] = c["successes"] / c["entrants"] if c["entrants"] else None
    progress(f"Entrant base rate: {n_rec_s}/{n_rec} recent entrants reached {thr:,} "
             f"{config.ECONOMICS[platform]['unit']}; {p_ref:.1%} of 1-2-year-old entrants did")
    return plat


# ----------------------------------------------------------------------------
# Temporal holdout backtest + empirical-Bayes choice of the shrinkage strength
# ----------------------------------------------------------------------------
def backtest(niches: list[Niche], min_old_expected: float = 1.0) -> dict:
    """Does a niche's OLD cohort (added 2-4 years ago) predict which RECENT entrants
    succeed, beyond an age-only baseline?  Prediction for each recent entrant =
    age-expected rate x the niche's old O/E multiplier (shrunk with strength k).
    k is chosen on this holdout; if no k beats the baseline, niche odds are not trusted."""
    rows = []   # (baseline p, outcome, old O, old E)
    used = 0
    for n in niches:
        c = n.metrics.get("cohort") or {}
        per = c.get("_recent") or []
        if c.get("old_expected", 0) < min_old_expected or not per:
            continue
        used += 1
        rows += [(p, y, c["old_successes"], c["old_expected"]) for p, y in per]
    ys = [r[1] for r in rows]
    if len(rows) < 30 or sum(ys) < 5:
        return {"status": "insufficient", "entrants": len(rows), "successes": sum(ys), "niches": used}
    b_base = sum((p - y) ** 2 for p, y, _, _ in rows) / len(rows)
    grid = []
    for k in config.PRIOR_GRID:
        ps = [min(0.99, p * ratio(o, e, k)) for p, _, o, e in rows]
        b = sum((q - y) ** 2 for q, y in zip(ps, ys)) / len(rows)
        grid.append((k, 1 - b / b_base, ps))
    k, bss, ps = max(grid, key=lambda g: g[1])
    auc_model, auc_base = _auc(ps, ys), _auc([r[0] for r in rows], ys)
    return {"status": "ok", "entrants": len(rows), "successes": int(sum(ys)), "niches": used,
            "best_k": k, "brier_skill": bss, "auc": auc_model, "auc_age_only": auc_base,
            "grid": [(g[0], round(g[1], 4)) for g in grid],
            "verdict": (f"niche history adds signal (Brier skill {bss:+.3f}); niche odds are used, shrunk with k={k}"
                        if bss > 0 else
                        "niche history did NOT beat the age-only baseline; odds are shrunk hard toward the platform rate")}


def _auc(ps: list[float], ys: list[int]) -> Optional[float]:
    """Mann-Whitney AUC with average ranks for ties."""
    npos = sum(ys)
    nneg = len(ys) - npos
    if not npos or not nneg:
        return None
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    ranks = [0.0] * len(ps)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and ps[order[j + 1]] == ps[order[i]]:
            j += 1
        for t in range(i, j + 1):
            ranks[order[t]] = (i + j) / 2 + 1
        i = j + 1
    rpos = sum(r for r, y in zip(ranks, ys) if y)
    return (rpos - npos * (npos + 1) / 2) / (npos * nneg)
