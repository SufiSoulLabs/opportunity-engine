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


def _rev_per_unit(rng, platform: str, S: int) -> tuple[np.ndarray, float]:
    sh = config.ECONOMICS[platform]["shared"]
    if platform == "wordpress":
        conv = _lognormal(rng, sh["paid_conversion"], (S, 1))
        arpu = _lognormal(rng, sh["arpu_year_usd"], (S, 1))
        return conv * arpu / 12.0, sh["paid_conversion"][1] * sh["arpu_year_usd"][1] / 12.0
    return _lognormal(rng, sh["net_rev_per_user_month_usd"], (S, 1)), sh["net_rev_per_user_month_usd"][1]


def simulate(niches: list[Niche], platform: str, plat: dict, seed: int = 7) -> None:
    survivors = [n for n in niches if n.passed]
    if not survivors:
        return
    S, N = config.SIMULATIONS, len(survivors)
    rng = np.random.default_rng(seed)
    k = plat.get("k", config.NO_SKILL_PRIOR)
    p_ref = plat.get("p_ref", 0.05)
    pooled = np.array(plat.get("winner_demands") or [config.TRACTION[platform]], dtype=float)

    rev, rev_p50 = _rev_per_unit(rng, platform, S)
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
    hazard = np.array([bool(n.metrics.get("owner_hazard")) for n in survivors])
    if hazard.any():   # owner entry (Wen & Zhu 2019; Zhu & Liu 2018): assumption, capped at 1
        hit = np.minimum(1.0, _lognormal(rng, config.OWNER_HAZARD_DURABILITY, (S, N)))
        dur = dur * np.where(hazard[None, :], hit, 1.0)

    if_works_units = PAY * dem * (mom ** config.MOMENTUM_ELASTICITY) * noise_m
    if_works_mrr = if_works_units * rev * dur
    mrr = P * if_works_mrr                                          # expected (risk-weighted) MRR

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
    for i, n in enumerate(survivors):
        n.ev = {
            "mrr_p10": float(pct[0, i]), "mrr_p25": float(pct[1, i]),
            "mrr_p50": float(pct[2, i]), "mrr_p90": float(pct[3, i]),
            "odds_p10": float(pP[0, i]), "odds_p50": float(pP[1, i]), "odds_p90": float(pP[2, i]),
            "if_works_mrr_p10": float(pW[0, i]), "if_works_mrr_p50": float(pW[1, i]),
            "if_works_mrr_p90": float(pW[2, i]),
            "if_works_units_p50": float(pU[1, i]),
            "payoff_source": payoff_src[i],
            "top_k_stability": float(topk[i]),
            "revenue_per_unit_month_p50": rev_p50,
        }
    rank_key = f"mrr_p{config.RANK_BY_PERCENTILE}"
    for r, n in enumerate(sorted(survivors, key=lambda n: -n.ev[rank_key]), start=1):
        n.ev["rank"] = r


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
