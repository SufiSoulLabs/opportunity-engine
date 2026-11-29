"""Risk-adjusted expected value by Monte Carlo, with rank-stability.

Month-12 MRR =
    displaceable demand            (measured)
  × entrant capture                (1 / (effective competitors + 2), ± spread)
  × momentum                       (measured; neutral + wider noise if unmeasured)
  × month-12 ramp                  (assumption)
  × monetization                   (assumption; shared across niches per draw)
  × platform-risk durability       (rule-based penalty)

Multiplicative on purpose: a near-zero anywhere kills the opportunity.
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


def simulate(niches: list[Niche], platform: str, seed: int = 7) -> None:
    survivors = [n for n in niches if n.passed]
    if not survivors:
        return
    S, N = config.SIMULATIONS, len(survivors)
    rng = np.random.default_rng(seed)
    econ = config.ECONOMICS[platform]

    # Shared platform-wide monetization draw (same for every niche within a simulation)
    if platform == "wordpress":
        conv = _lognormal(rng, econ["shared"]["paid_conversion"], (S, 1))
        arpu = _lognormal(rng, econ["shared"]["arpu_year_usd"], (S, 1))
        rev_per_unit = conv * arpu / 12.0
        rev_p50 = econ["shared"]["paid_conversion"][1] * econ["shared"]["arpu_year_usd"][1] / 12.0
    else:
        rev_per_unit = _lognormal(rng, econ["shared"]["net_rev_per_user_month_usd"], (S, 1))
        rev_p50 = econ["shared"]["net_rev_per_user_month_usd"][1]

    disp = np.array([n.metrics["displaceable_demand"] for n in survivors])[None, :]
    base_cap = np.array([1.0 / (n.metrics["effective_competitors"] + 2.0) for n in survivors])[None, :]
    mom_meas = np.array([n.metrics["momentum"] is not None for n in survivors])
    mom = np.array([np.clip(n.metrics["momentum"] or 1.0, 0.5, 2.0) for n in survivors])[None, :]
    dur = np.array([config.PLATFORM_RISK_PENALTY[n.metrics["platform_risk"]] for n in survivors])[None, :]

    cap = base_cap * _lognormal(rng, config.ENTRANT_CAPTURE_SPREAD, (S, N))
    ramp = _lognormal(rng, econ["niche"]["month12_ramp"], (S, N))
    dem = _lognormal(rng, config.DEMAND_MEASUREMENT_SPREAD[platform], (S, N))
    noise_m = np.where(mom_meas[None, :],
                       _lognormal(rng, config.MOMENTUM_NOISE_SPREAD, (S, N)),
                       _lognormal(rng, (0.7, 1.0, 1.4), (S, N)))
    captured = disp * dem * cap * ramp * mom * noise_m
    mrr = captured * rev_per_unit * dur                     # (S, N)

    # Rank stability: share of simulations in which each niche lands in the top K
    k = min(config.TOP_K_STABILITY, N)
    order = np.argsort(-mrr, axis=1)[:, :k]
    topk = np.zeros(N)
    for j in range(k):
        np.add.at(topk, order[:, j], 1)
    topk /= S
    win = np.bincount(order[:, 0], minlength=N) / S

    pct = np.percentile(mrr, [10, 25, 50, 90], axis=0)
    cap_pct = np.percentile(captured, [10, 50, 90], axis=0)
    for i, n in enumerate(survivors):
        n.ev = {
            "mrr_p10": float(pct[0, i]), "mrr_p25": float(pct[1, i]),
            "mrr_p50": float(pct[2, i]), "mrr_p90": float(pct[3, i]),
            "captured_p10": float(cap_pct[0, i]), "captured_p50": float(cap_pct[1, i]),
            "captured_p90": float(cap_pct[2, i]),
            "top_k_stability": float(topk[i]), "win_rate": float(win[i]),
            "drivers_p50": {
                "displaceable_demand": float(disp[0, i]),
                "entrant_capture": float(base_cap[0, i]),
                "momentum": float(mom[0, i]),
                "month12_ramp": econ["niche"]["month12_ramp"][1],
                "revenue_per_unit_month": rev_p50,
                "durability": float(dur[0, i]),
            },
        }

    rank_key = f"mrr_p{config.RANK_BY_PERCENTILE}"
    for r, n in enumerate(sorted(survivors, key=lambda n: -n.ev[rank_key]), start=1):
        n.ev["rank"] = r
