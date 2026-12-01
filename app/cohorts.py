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

import numpy as np

from . import clock, config, store
from .adapters import apify, atlassian, wordpress
from .models import Listing, Niche
from .niches import NicheModel


def _age_days(l: Listing) -> Optional[int]:
    return (clock.now() - l.added).days if l.added else None


def _parse_iso(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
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
                progress: Callable[[str], None],
                full_pool: Optional[list[Listing]] = None,
                save_snapshot: bool = True) -> dict:
    """Mutates niche.metrics['cohort'] for every niche passed in. Returns platform-level stats."""
    if not niches:
        return {}
    by_id = {n.id: n for n in niches}
    if full_pool is not None:
        raw = full_pool
        crawl = {"crawled": len(raw), "reported_total": len(raw), "coverage": 1.0}
    elif platform == "wordpress":
        raw = await wordpress.full_directory(progress)
        crawl = dict(wordpress.CRAWL_STATS)
    elif platform == "atlassian":
        raw = await atlassian.full_marketplace(progress)
        crawl = dict(atlassian.CRAWL_STATS)
    else:
        raw = await apify.full_store(progress)
        crawl = dict(apify.CRAWL_STATS)
    unknown = sum(1 for l in raw if l.demand != l.demand)
    raw = [l for l in raw if l.demand == l.demand]     # unknown demand is not a failure: drop it
    if unknown:
        progress(f"Dropped {unknown:,} listings whose usage numbers are missing from the API")
    rb = config.REGIME_BREAKS.get(platform)
    rb_cats = rb["categories"] if rb else set()
    if save_snapshot and not clock.is_frozen() and store.save_frame_snapshot(
            platform, [(l.id, l.demand, int(bool(set(l.extra.get("categories") or []) & rb_cats)))
                       for l in raw]):
        progress("Saved this month's full-catalogue snapshot (used to measure post-change newcomer odds)")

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

    # Platform-owner activity per niche (Wen & Zhu 2019; Zhu & Liu 2018), from FULL membership
    owners = config.PLATFORM_OWNERS.get(platform, set())

    def _is_owner(l: Listing) -> bool:
        return ((l.author or "").strip().lower() in owners
                or (platform == "apify" and l.extra.get("username") in owners))

    owner_ls = {nid: [l for l in mem.values() if _is_owner(l)] for nid, mem in members.items()}
    if platform in ("apify", "atlassian"):
        fetch_meta = apify.actor_details if platform == "apify" else atlassian.version_dates
        ometa = await fetch_meta([l.id for ls in owner_ls.values() for l in ls], progress)
        for ls in owner_ls.values():
            for l in ls:
                l.added = _parse_iso((ometa.get(l.id) or (None, None))[0]) or l.added

    sampled_from: dict[int, int] = {}
    weight: dict[str, float] = {}   # inverse sampling probability, so forced top-10 can't inflate odds
    if platform in ("apify", "atlassian"):
        fetch_meta = apify.actor_details if platform == "apify" else atlassian.version_dates
        rng = random.Random(0)
        want: list[str] = []
        for nid, mem in members.items():
            ls = sorted(mem.values(), key=lambda l: -l.demand)
            top, rest = ls[:10], ls[10:]
            cap = config.COHORT_DETAIL_SAMPLE[platform]
            picked = rng.sample(rest, cap - len(top)) if len(rest) > cap - len(top) else rest
            sample = top + picked
            for l in picked:
                weight[l.id] = len(rest) / max(len(picked), 1)
            sampled_from[nid] = len(ls)
            members[nid] = {l.id: l for l in sample}
            want += [l.id for l in sample]
        meta = await fetch_meta(want, progress)
        for mem in members.values():
            for l in mem.values():
                cr, mo = meta.get(l.id, (None, None))
                l.added = _parse_iso(cr) or l.added
                l.last_updated = _parse_iso(mo) or l.last_updated

    thr = config.TRACTION[platform]
    RB, OB = config.RECENT_AGE_BUCKETS, config.OLD_AGE_BUCKETS
    # Newcomer odds only: drop entrants launched by the platform owner or by an author who
    # already had an established listing (they launch into an existing user base).
    # Put `members` first so deduplication inside _backed_ids keeps the fetched `l.added` dates!
    pop_members = [l for mem in members.values() for l in mem.values()]
    backed = _backed_ids(pop_members + [l for n in niches for l in n.listings] + raw, platform)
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
            "owner_listings": len(owner_ls[nid]),
            "owner_recent": [{"title": l.title, "url": l.url,
                              "added": l.added.date().isoformat() if l.added else None}
                             for l in owner_ls[nid]
                             if (_age_days(l) is not None and _age_days(l) <= config.OWNER_RECENT_DAYS)][:5],
            "_recent": per,   # (age-expected p, outcome) per recent entrant, for the backtest
        }

    plat = {"p_ref": p_ref, "bucket_rates": {f"{a}-{b}d": r for (a, b), r in r_rates.items()},
            "entrants": n_rec, "successes": n_rec_s, "old_entrants": n_old, "old_successes": n_old_s,
            "backed_excluded": sum(excluded.values()),
            "winner_demands": winners_all, "crawl": crawl, "unknown_demand_dropped": unknown,
            "owner_effect": owner_effect(indie, owner_ls, thr, weight)}
    bt = backtest(niches)
    plat["backtest"] = bt
    k = bt["best_k"] if bt.get("status") == "ok" and bt.get("skill") else config.NO_SKILL_PRIOR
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
# R2: Measure (don't assume) whether platform-owner entry hurts newcomers
# (Foerderer et al. 2018 ISR found Google Photos HELPED small apps; Wen & Zhu 2019
# and Zhu & Liu 2018 found harm. Measure it on this platform's actual catalogue.)
# ----------------------------------------------------------------------------
_OE_BUCKETS = ((90, 180), (180, 365), (365, 730), (730, 1095), (1095, 1460), (1460, 2190))


def owner_effect(indie: dict[int, list[Listing]], owner_ls: dict[int, list[Listing]],
                 thr: float, weight: dict[str, float], seed: int = 0) -> dict:
    """Before-vs-after age-standardised newcomer success around platform-owner entries.

    Each newcomer is compared against the platform-wide success rate for entrants of the exact
    same age (which serves as the control trend). Bootstrapped over treated niches for a 90% CI.
    Only if the entire 90% CI is below 1.0 do we conclude owner entry hurts newcomers here.
    """
    from datetime import timedelta
    all_ent = [_entrants(ls, _OE_BUCKETS) for ls in indie.values()]
    rates = _bucket_rates(all_ent, thr, _OE_BUCKETS, weight)
    now = clock.now()
    pairs: list[tuple[float, float, float, float]] = []   # (Ob, Eb, Oa, Ea) per treated niche
    for nid, ols in owner_ls.items():
        dates = [l.added for l in ols if l.added and 180 <= (now - l.added).days <= 5 * 365]
        if not dates:
            continue
        t_in = min(dates)
        bef_l = [l for l in indie[nid] if l.added and (t_in - timedelta(days=730)) <= l.added < t_in]
        aft_l = [l for l in indie[nid] if l.added and t_in <= l.added < (t_in + timedelta(days=730))]
        Ob, Eb, _ = _oe(_entrants(bef_l, _OE_BUCKETS), rates, thr, weight)
        Oa, Ea, _ = _oe(_entrants(aft_l, _OE_BUCKETS), rates, thr, weight)
        if Eb > 0 and Ea > 0:
            pairs.append((Ob, Eb, Oa, Ea))
    if len(pairs) < 3:
        return {"status": "insufficient", "treated_niches": len(pairs), "hurts": False, "helps": False,
                "verdict": f"too few niches ({len(pairs)}) with before/after owner history to measure harm; flag only"}
    arr = np.array(pairs, dtype=float)
    r0 = float(arr[:, 0].sum() / arr[:, 1].sum())
    r1 = float(arr[:, 2].sum() / arr[:, 3].sum())
    eff = (r1 + 0.05) / (r0 + 0.05)   # small smoothing so 0/E never divides by zero
    rng = np.random.default_rng(seed)
    draws = []
    m = len(pairs)
    for _ in range(config.BACKTEST_BOOTSTRAP):
        idx = rng.integers(0, m, m)
        s = arr[idx].sum(axis=0)
        if s[1] > 0 and s[3] > 0:
            draws.append((s[2] / s[3] + 0.05) / (s[0] / s[1] + 0.05))
    lo_q, hi_q = config.BACKTEST_CI
    ci = [float(np.percentile(draws, lo_q)), float(np.percentile(draws, hi_q))]
    hurts = ci[1] < 1.0
    helps = ci[0] > 1.0
    if hurts:
        verdict = f"owner entry hurts newcomers here (after/before {eff:.2f}×, 90% CI {ci[0]:.2f}–{ci[1]:.2f}×); durability cut"
    elif helps:
        verdict = f"owner entry coincides with higher newcomer success ({eff:.2f}×, 90% CI {ci[0]:.2f}–{ci[1]:.2f}×); flag only"
    else:
        verdict = f"no clear harm after owner entry ({eff:.2f}×, 90% CI {ci[0]:.2f}–{ci[1]:.2f}× across {m} niches); flag only, no durability cut"
    return {"status": "ok", "treated_niches": m, "before_oe": round(r0, 3), "after_oe": round(r1, 3),
            "after_vs_before": round(eff, 3), "ci": [round(ci[0], 3), round(ci[1], 3)],
            "hurts": hurts, "helps": helps, "verdict": verdict}


# ----------------------------------------------------------------------------
# Temporal holdout backtest, out-of-sample choice of the shrinkage strength, and a
# niche-level bootstrap CI (Bailey & López de Prado: picking the best of N configs
# inflates skill, so report OOS skill, its uncertainty, and how many configs were tried).
# ----------------------------------------------------------------------------
BT_REPEATS = 10


def _wauc(codes: np.ndarray, U: int, y: np.ndarray, w: np.ndarray) -> Optional[float]:
    """Weighted Mann-Whitney AUC; `codes` = rank codes of the predictions (ties share a code)."""
    P = np.bincount(codes, w * y, U)
    N = np.bincount(codes, w * (1 - y), U)
    tp, tn = P.sum(), N.sum()
    if tp <= 0 or tn <= 0:
        return None
    below = np.cumsum(N) - N
    return float((P * (below + 0.5 * N)).sum() / (tp * tn))


def backtest(niches: list[Niche], min_old_expected: float = 1.0, seed: int = 0,
             n_boot: Optional[int] = None) -> dict:
    """Does a niche's OLD cohort (added 2-4 years ago) predict which RECENT entrants
    succeed, beyond an age-only baseline?  Prediction for each recent entrant =
    age-expected rate x the niche's old O/E multiplier (shrunk with strength k).

    Honest version: k is picked on half the niches and scored on the other half (2-fold,
    swapped, repeated over random splits), so the reported skill is out-of-sample. A
    bootstrap over niches gives a CI. Niche odds are trusted only if the CI's lower
    bound is above zero."""
    base, ys, Os, Es, gs = [], [], [], [], []
    used = 0
    for n in niches:
        c = n.metrics.get("cohort") or {}
        per = c.get("_recent") or []
        if c.get("old_expected", 0) < min_old_expected or not per:
            continue
        for p, y in per:
            base.append(p); ys.append(y); Os.append(c["old_successes"]); Es.append(c["old_expected"]); gs.append(used)
        used += 1
    if len(ys) < 30 or sum(ys) < 5 or used < 4:
        return {"status": "insufficient", "entrants": len(ys), "successes": int(sum(ys)), "niches": used}
    p0, y, O, E, G = (np.array(a, dtype=float) for a in (base, ys, Os, Es, gs))
    G = G.astype(int)
    grid_k = np.array(config.PRIOR_GRID, dtype=float)
    pred = np.minimum(0.99, p0[None, :] * (O[None, :] + grid_k[:, None]) / (E[None, :] + grid_k[:, None]))
    se = (pred - y[None, :]) ** 2
    b_base = float(((p0 - y) ** 2).mean())
    in_sample = 1 - se.mean(axis=1) / b_base
    best_full = int(np.argmax(in_sample))

    # out-of-sample predictions: repeated 2-fold over niches
    rng = np.random.default_rng(seed)
    oos = np.zeros_like(y)
    for _ in range(BT_REPEATS):
        perm = rng.permutation(used)
        half = np.zeros(used, dtype=bool)
        half[perm[: used // 2]] = True
        in_a = half[G]
        for train, test in ((in_a, ~in_a), (~in_a, in_a)):
            kk = int(np.argmin(se[:, train].mean(axis=1)))
            oos[test] += pred[kk, test]
    oos /= BT_REPEATS

    se_oos, se_base = (oos - y) ** 2, (p0 - y) ** 2
    skill = 1 - se_oos.mean() / b_base
    codes_m = np.unique(oos, return_inverse=True)[1]; Um = codes_m.max() + 1
    codes_b = np.unique(p0, return_inverse=True)[1]; Ub = codes_b.max() + 1
    ones = np.ones_like(y)
    auc_m, auc_b = _wauc(codes_m, Um, y, ones), _wauc(codes_b, Ub, y, ones)

    # niche-level (cluster) bootstrap
    sk, lift = [], []
    for _ in range(n_boot or config.BACKTEST_BOOTSTRAP):
        w = np.bincount(rng.integers(0, used, used), minlength=used)[G].astype(float)
        bb = (w * se_base).sum()
        if bb <= 0:
            continue
        sk.append(1 - (w * se_oos).sum() / bb)
        am, ab = _wauc(codes_m, Um, y, w), _wauc(codes_b, Ub, y, w)
        if am is not None and ab is not None:
            lift.append(am - ab)
    lo_q, hi_q = config.BACKTEST_CI
    ci = [float(np.percentile(sk, lo_q)), float(np.percentile(sk, hi_q))]
    lift_ci = [float(np.percentile(lift, lo_q)), float(np.percentile(lift, hi_q))] if lift else None
    has_skill = ci[0] > 0
    k = float(grid_k[best_full])
    m_mod = murphy_decomposition(oos, y)
    m_age = murphy_decomposition(p0, y)
    d_rel = m_mod["reliability"] - m_age["reliability"]
    d_res = m_mod["resolution"] - m_age["resolution"]
    if d_res <= 0 and d_rel > 0:
        diag = "worse calibration and no extra separation over age"
    elif d_rel > d_res and d_rel > 1e-5:
        diag = "separates niches slightly, but calibration error eats the gain"
    elif d_res <= 1e-5:
        diag = "probabilities are honest, but niche history barely separates winners from age alone"
    else:
        diag = "adds real separation over age with honest probabilities"
    return {"status": "ok", "entrants": len(ys), "successes": int(y.sum()), "niches": used,
            "best_k": k, "brier_skill": float(skill), "skill_ci": ci, "ci_level": hi_q - lo_q,
            "brier_skill_in_sample": float(in_sample[best_full]),
            "auc": auc_m, "auc_age_only": auc_b, "auc_lift_ci": lift_ci,
            "murphy": m_mod, "murphy_age_only": m_age, "murphy_diagnosis": diag,
            "configs_tried": len(grid_k), "skill": has_skill,
            "grid": [(float(g), round(float(s), 4)) for g, s in zip(grid_k, in_sample)],
            "verdict": (f"niche history adds out-of-sample signal (Brier skill {skill:+.3f}, "
                        f"{hi_q - lo_q}% CI {ci[0]:+.3f}…{ci[1]:+.3f}); niche odds are used, shrunk with k={k:g}"
                        if has_skill else
                        f"no measurable niche skill (out-of-sample Brier skill {skill:+.3f}, "
                        f"{hi_q - lo_q}% CI {ci[0]:+.3f}…{ci[1]:+.3f}); odds stay close to the platform base rate")}


def murphy_decomposition(p: np.ndarray, y: np.ndarray, n_bins: int = 10) -> dict:
    """Murphy (1973) Brier score decomposition: Brier_binned = Reliability - Resolution + Uncertainty.

    - reliability: calibration error (0 is perfect; lower is better).
    - resolution:  ability to separate outcomes from the base rate (higher is better).
    - uncertainty: ybar * (1 - ybar), fixed by the base rate.
    """
    p = np.asarray(p, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(y)
    if n == 0:
        return {"reliability": 0.0, "resolution": 0.0, "uncertainty": 0.0, "brier": 0.0}
    ybar = float(y.mean())
    unc = ybar * (1.0 - ybar)
    uniq = np.unique(p)
    if len(uniq) <= n_bins:
        bins = [p == u for u in uniq]
    else:
        edges = np.unique(np.quantile(p, np.linspace(0.0, 1.0, n_bins + 1)))
        idx = np.clip(np.digitize(p, edges[1:-1], right=True), 0, len(edges) - 2)
        bins = [idx == k for k in range(len(edges) - 1)]
    rel = res = 0.0
    for mask in bins:
        nk = int(mask.sum())
        if nk == 0:
            continue
        pk = float(p[mask].mean())
        yk = float(y[mask].mean())
        rel += (nk / n) * (pk - yk) ** 2
        res += (nk / n) * (yk - ybar) ** 2
    return {"reliability": float(rel), "resolution": float(res), "uncertainty": float(unc),
            "brier": float(((p - y) ** 2).mean()), "brier_binned": float(rel - res + unc)}


def _auc(ps: list[float], ys: list[int]) -> Optional[float]:
    """Mann-Whitney AUC with average ranks for ties."""
    p = np.asarray(ps, dtype=float)
    codes = np.unique(p, return_inverse=True)[1]
    return _wauc(codes, int(codes.max()) + 1 if len(codes) else 0, np.asarray(ys, dtype=float), np.ones_like(p))
