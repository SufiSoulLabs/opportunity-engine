"""Risk-adjusted expected value from MEASURED entrant base rates, with rank stability.

Expected MRR =
    P(traction)      platform rate for a 1-2-year-old entrant x this niche's age-standardised
                     observed/expected multiplier (Gamma posterior; shrinkage strength chosen
                     by the temporal backtest, so small samples can't overclaim)
  × payoff          demand that successful entrants actually reached — resampled from this
                     niche's own winners, else from platform-wide winners — capped by what
                     is displaceable here (or what this niche's winners demonstrably reached)
  × momentum^0.5    measured; neutral with wider noise if unmeasured
  × revenue/unit    assumption; shared across niches per draw so it can't fake rank noise
  × durability      platform-risk penalty × platform-owner-entry hazard (lognormal, 0.5–1.0)

The odds and the payoff are also reported separately ("odds" and "if it works"),
which is what a capital allocator actually needs.
"""
from __future__ import annotations

import numpy as np

from . import config
from .models import Niche

Z90 = 1.2815515655446004


def _lognormal(rng: np.random.Generator, p: tuple[float, float, float], size) -> np.ndarray:
    p10, p50, p90 = p
    sigma = (np.log(p90) - np.log(p10)) / (2 * Z90)
    return np.exp(np.log(p50) + sigma * rng.standard_normal(size))


def _rev_per_unit(rng, platform: str, S: int, survivors: list[Niche]) -> tuple[np.ndarray, list[float]]:
    sh = config.ECONOMICS[platform]["shared"]
    if platform == "wordpress":
        conv = _lognormal(rng, sh["paid_conversion"], (S, 1))
        arpu = _lognormal(rng, sh["arpu_year_usd"], (S, 1))
        p50 = sh["paid_conversion"][1] * sh["arpu_year_usd"][1] / 12.0
        return conv * arpu / 12.0, [p50] * len(survivors)
    if platform in ("atlassian", "hubspot"):
        paid_share = _lognormal(rng, sh["paid_site_share"], (S, 1))
        fallback = _lognormal(rng, sh["fallback_price_month_usd"], (S, 1))
        N = len(survivors)
        mat = np.zeros((S, N))
        p50s = []
        for i, n in enumerate(survivors):
            mp = n.metrics.get("measured_price_25u")
            if mp and mp > 0:
                # Real price measured from Atlassian /pricing/cloud/live (+/-15% team-size spread)
                mat[:, i] = paid_share[:, 0] * float(mp) * _lognormal(rng, (0.85, 1.0, 1.15), S)
                p50s.append(sh["paid_site_share"][1] * float(mp))
            else:
                mat[:, i] = paid_share[:, 0] * fallback[:, 0]
                p50s.append(sh["paid_site_share"][1] * sh["fallback_price_month_usd"][1])
        return mat, p50s
    p50 = sh["net_rev_per_user_month_usd"][1]
    return _lognormal(rng, sh["net_rev_per_user_month_usd"], (S, 1)), [p50] * len(survivors)


def reservation_value(w: np.ndarray, cost: float, p: np.ndarray | None = None) -> float:
    """Weitzman (1979) Pandora's-box reservation value z solving E[p * max(w - z, 0)] = cost.

    When peeking inside a niche costs `cost` (one 14-day test slot), open the niche with the
    highest reservation value, and stop once your best found option beats every unopened niche.
    Wide-upside niches get a higher reservation value than narrow 'safe' ones of equal mean.
    """
    w = np.asarray(w, dtype=float)
    pw = w if p is None else np.asarray(p, dtype=float) * w
    ev_0 = float(pw.mean())
    if cost <= 0:
        return float(w.max()) if len(w) else 0.0
    if ev_0 <= cost:
        return ev_0 - cost   # negative: not worth opening even compared with 0
    lo, hi = 0.0, float(w.max())
    if hi <= 0:
        return -cost
    p_arr = None if p is None else np.asarray(p, dtype=float)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        excess = np.maximum(w - mid, 0.0)
        val = float((excess if p_arr is None else p_arr * excess).mean())
        if val > cost:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def simulate(niches: list[Niche], platform: str, plat: dict, seed: int = 7) -> None:
    survivors = [n for n in niches if n.passed]
    if not survivors:
        return
    S, N = config.SIMULATIONS, len(survivors)
    rng = np.random.default_rng(seed)
    k = plat.get("k", config.NO_SKILL_PRIOR)
    p_ref = plat.get("p_ref", 0.05)
    pooled = np.array(plat.get("winner_demands") or [config.TRACTION[platform]], dtype=float)

    rev, rev_p50s = _rev_per_unit(rng, platform, S, survivors)
    P = np.zeros((S, N))
    PAY = np.zeros((S, N))
    payoff_src = []
    for i, n in enumerate(survivors):
        c = n.metrics.get("cohort") or {"successes": 0, "expected": 0.0, "winner_demands": []}
        # age-standardised O/E multiplier, Gamma posterior (prior mean 1, strength k)
        mult = rng.gamma(c.get("obs", c["successes"]) + k, 1.0 / (c["expected"] + k), size=S)
        P[:, i] = np.minimum(0.95, p_ref * mult)
        own = np.array(c.get("winner_demands") or [], dtype=float)
        disp = n.metrics["displaceable_demand"]
        if len(own) >= config.MIN_OWN_WINNERS_FOR_PAYOFF:
            cap = max(disp, float(own.max()))
            PAY[:, i] = np.minimum(rng.choice(own, size=S), cap)
            payoff_src.append("niche winners")
        else:
            PAY[:, i] = np.minimum(rng.choice(pooled, size=S), max(disp, config.TRACTION[platform]))
            payoff_src.append("platform winners (capped by displaceable demand)")

    mom_meas = np.array([n.metrics["momentum"] is not None for n in survivors])
    mom = np.array([np.clip(n.metrics["momentum"] or 1.0, 0.5, 2.0) for n in survivors])[None, :]
    noise_m = np.where(mom_meas[None, :], _lognormal(rng, config.MOMENTUM_NOISE_SPREAD, (S, N)),
                       _lognormal(rng, (0.7, 1.0, 1.4), (S, N)))
    dem = _lognormal(rng, config.DEMAND_MEASUREMENT_SPREAD[platform], (S, N))
    dur = np.array([config.PLATFORM_RISK_PENALTY[n.metrics["platform_risk"]] for n in survivors])[None, :]
    oe = plat.get("owner_effect")
    # R2 (Foerderer 2018 vs Wen & Zhu 2019): only cut durability if platform data shows owner entry
    # actually hurts newcomers (or if owner_effect wasn't computed, e.g. small/unit test).
    apply_owner_cut = True if oe is None else bool(oe.get("hurts"))
    hazard = np.array([bool(n.metrics.get("owner_hazard")) for n in survivors])
    if apply_owner_cut and hazard.any():
        hit = np.minimum(1.0, _lognormal(rng, config.OWNER_HAZARD_DURABILITY, (S, N)))
        dur = dur * np.where(hazard[None, :], hit, 1.0)

    if_works_units = PAY * dem * (mom ** config.MOMENTUM_ELASTICITY) * noise_m
    if_works_mrr = if_works_units * rev * dur
    mrr = P * if_works_mrr                                          # expected (risk-weighted) MRR

    # R1: Weitzman (1979) Pandora's-box search. Zero cash spent, so slot cost = median niche E[MRR].
    slot_cost = float(np.median(mrr.mean(axis=0))) * config.PANDORA_SLOT_COST_FRAC
    res_vals = [reservation_value(if_works_mrr[:, i], slot_cost, P[:, i]) for i in range(N)]

    # R4: Exit value if it works (Acquire.com Jan 2026: 3.9x annual profit, ASSUMPTION)
    mult_exit = _lognormal(rng, config.EXIT_PROFIT_MULTIPLE, (S, 1))
    exit_val = if_works_mrr * 12.0 * config.EXIT_PROFIT_MARGIN * mult_exit

    kk = min(config.TOP_K_STABILITY, N)
    order = np.argsort(-mrr, axis=1)[:, :kk]
    topk = np.zeros(N)
    for j in range(kk):
        np.add.at(topk, order[:, j], 1)
    topk /= S

    pct = np.percentile(mrr, [10, 25, 50, 90], axis=0)
    pP = np.percentile(P, [10, 50, 90], axis=0)
    pW = np.percentile(if_works_mrr, [10, 50, 90], axis=0)
    pU = np.percentile(if_works_units, [10, 50, 90], axis=0)
    pX = np.percentile(exit_val, [10, 50, 90], axis=0)
    for i, n in enumerate(survivors):
        n.ev = {
            "mrr_p10": float(pct[0, i]), "mrr_p25": float(pct[1, i]),
            "mrr_p50": float(pct[2, i]), "mrr_p90": float(pct[3, i]),
            "odds_p10": float(pP[0, i]), "odds_p50": float(pP[1, i]), "odds_p90": float(pP[2, i]),
            "if_works_mrr_p10": float(pW[0, i]), "if_works_mrr_p50": float(pW[1, i]),
            "if_works_mrr_p90": float(pW[2, i]),
            "if_works_units_p50": float(pU[1, i]),
            "exit_value_p10": float(pX[0, i]), "exit_value_p50": float(pX[1, i]),
            "exit_value_p90": float(pX[2, i]),
            "reservation_mrr": float(res_vals[i]),
            "slot_cost_mrr": slot_cost,
            "owner_cut_applied": bool(apply_owner_cut and hazard[i]),
            "price_measured": bool(n.metrics.get("measured_price_25u")),
            "measured_price_25u": n.metrics.get("measured_price_25u"),
            "payoff_source": payoff_src[i],
            "top_k_stability": float(topk[i]),
            "revenue_per_unit_month_p50": rev_p50s[i],
        }
    rank_key = f"mrr_p{config.RANK_BY_PERCENTILE}"
    ordered = sorted(survivors, key=lambda n: -n.ev[rank_key])
    for r, n in enumerate(ordered, start=1):
        n.ev["rank"] = r
    for r, n in enumerate(sorted(survivors, key=lambda n: -n.ev["reservation_mrr"]), start=1):
        n.ev["test_next_rank"] = r
    # v5.4: Respect the ~0.65 AUC niche ceiling by grouping overlapping top EV intervals
    # into a Tied Tier A instead of exaggerating small rank differences (#1 vs #3).
    if ordered:
        top_p25 = max(ordered[0].ev["mrr_p25"], 1e-6)
        top_p50 = max(ordered[0].ev["mrr_p50"], 1e-6)
        for n in ordered:
            e = n.ev
            if e["rank"] <= 8 and (e["mrr_p25"] >= 0.65 * top_p25 or e["mrr_p50"] >= 0.75 * top_p50):
                e["tier"] = "Tier A"
            elif e["mrr_p25"] >= 0.35 * top_p25:
                e["tier"] = "Tier B"
            else:
                e["tier"] = "Tier C"


def size_bias(niches: list[Niche]) -> dict:
    """Diagnostic: how much does the ranking just track market size?"""
    s = [n for n in niches if n.passed and n.ev]
    if len(s) < 5:
        return {}
    d = np.log([max(n.metrics["demand"], 1) for n in s])
    e = np.log([max(n.ev[f"mrr_p{config.RANK_BY_PERCENTILE}"], 1e-6) for n in s])
    u = np.array([n.metrics["underserved_share"] for n in s])
    o = np.log([max(n.ev["odds_p50"], 1e-6) for n in s])
    w = np.log([max(n.ev["if_works_mrr_p50"], 1e-6) for n in s])
    return {"corr_log_demand": float(np.corrcoef(d, e)[0, 1]),
            "corr_odds": float(np.corrcoef(d, o)[0, 1]),       # should be ~0: odds aren't size
            "corr_payoff": float(np.corrcoef(d, w)[0, 1]),     # legitimately >0: big niches pay more
            "corr_displaceable_share": float(np.corrcoef(u, e)[0, 1]), "n": len(s)}
