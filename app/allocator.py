"""Operations Research / Reinforcement Learning — Exploit-vs-Explore Sprint Allocator (v7.0).

Solves the post-Day-14 decision problem using Beta-Bernoulli Thompson Sampling
(a practical Bayes-optimal approximation to the Gittins Index):
  "Should I spend the next 2 weeks IMPROVING my best live app (EXPLOIT)
   or SHIPPING a fresh niche shot (EXPLORE)?"

Strictly post-launch decision support — zero effect on frozen Stage-1 EV or T3/T4/T5.
"""
from __future__ import annotations

from typing import Optional
import numpy as np

from . import config


_TRACTION_TARGET = {
    "atlassian": 100.0,
    "wordpress": 1000.0,
    "apify": 100.0,
    "hubspot": 100.0,
}


def _exploit_posterior(
    p_prior: float,
    installs: float,
    reviews: int,
    sprints_spent: int,
    d7_activation_pct: Optional[float],
    target_installs: float,
) -> tuple[float, float, float, str]:
    """Compute Beta(alpha, beta) posterior and diminishing-returns factor for a live app.

    Returns (alpha, beta, marginal_multiplier, reason_note).
    """
    p0 = float(np.clip(p_prior or 0.06, 0.01, 0.35))
    # Weak prior strength (equivalent to ~10 pseudo-trials) so real user signal dominates quickly
    k0 = 10.0
    a = p0 * k0
    b = (1.0 - p0) * k0

    ratio = max(0.0, float(installs)) / max(1.0, float(target_installs))
    sprints = max(1, int(sprints_spent))
    revs = max(0, int(reviews))

    # Evidence from observed installs vs sprints invested
    # Strong early installs raise alpha; flat installs across repeated sprints raise beta (anti-sunk-cost!)
    if ratio >= 0.50:
        a += 8.0 * min(2.0, ratio)
    elif ratio >= 0.15:
        a += 4.5 * (ratio / 0.50)
        b += 1.5 * max(0, sprints - 1)
    elif ratio >= 0.05:
        a += 1.2
        b += 4.0 * sprints
    else:
        b += 7.0 * sprints

    # 3-Review Cold-Start Cliff signal (Steam 4.1x prompt / Atlassian 1.1%->23.9% cliff)
    cliff_bonus = 1.0
    if revs >= 3:
        a += 4.0
    elif 1 <= revs <= 2 and ratio >= 0.10 and sprints <= 2:
        a += 2.5
        cliff_bonus = 1.35  # High marginal leverage of 1 sprint to cross the 3-review cliff!
    elif revs == 0 and sprints >= 2:
        b += 3.0

    # Day-7 activation (Weibull infant-mortality check)
    act_note = ""
    if d7_activation_pct is not None:
        act = float(np.clip(d7_activation_pct, 0.0, 100.0))
        if act >= 35.0:
            a += 3.0
        elif act < 15.0:
            b += 3.5
            act_note = " (low Day-7 activation — fix Day-1 onboarding before any acquisition spend)"

    # Diminishing returns per extra 2-week polish sprint on the same app
    diminish = (0.76 ** max(0, sprints - 1)) * cliff_bonus

    if 1 <= revs <= 2 and ratio >= 0.10 and sprints <= 2:
        reason = (
            f"{int(installs)} installs & {revs} review{'s' if revs != 1 else ''} after {sprints} sprint(s) — "
            f"only {3 - revs} review(s) short of the 3-review cliff; 1 focused sprint has high marginal upside{act_note}."
        )
    elif ratio >= 0.50:
        reason = f"Strong traction ({int(installs)} installs, {revs} reviews) — compounding momentum favors polishing & monetizing{act_note}."
    elif ratio < 0.08 and sprints >= 2:
        reason = f"Stalled at {int(installs)} installs & {revs} reviews after {sprints} sprints — diminishing returns; stop polishing and ship next shot."
    else:
        reason = f"Early signal ({int(installs)} installs, {revs} reviews, {sprints} sprint(s)) — weighed against fresh-shot upside{act_note}."

    return a, b, float(diminish), reason


def recommend_next_sprint(
    live_apps: list[dict],
    untested_niches: list[dict],
    platform: str = "atlassian",
    *,
    has_beachhead: bool = False,
    draws: int = 3000,
    seed: int = 42,
) -> dict:
    """Run seeded Thompson Sampling across live apps (EXPLOIT) vs top untested niches (EXPLORE).

    Each item in `live_apps` supports:
      {name, niche_label, installs, reviews, sprints_spent, p_prior, if_works_mrr, d7_activation_pct}
    Each item in `untested_niches` is a ranked niche dict from a run payload.
    """
    rng = np.random.default_rng(seed)
    target = _TRACTION_TARGET.get(platform, 100.0)
    default_mrr = 2500.0

    import re
    def _sig(s: str) -> frozenset[str]:
        return frozenset(re.findall(r"[a-z0-9]+", (s or "").lower()))

    arms: list[dict] = []
    live_sigs: set[frozenset[str]] = set()

    for app in live_apps:
        lbl = (app.get("niche_label") or app.get("name") or "Live App").strip()
        live_sigs.add(_sig(lbl))
        p_prior = float(app.get("p_prior") or 0.06)
        mrr = float(app.get("if_works_mrr") or default_mrr)
        installs = float(app.get("installs") or 0.0)
        reviews = int(app.get("reviews") or 0)
        sprints = max(1, int(app.get("sprints_spent") or 1))
        d7 = app.get("d7_activation_pct")
        d7_val = float(d7) if d7 is not None and d7 != "" else None

        a, b, mult, reason = _exploit_posterior(p_prior, installs, reviews, sprints, d7_val, target)
        samples = rng.beta(a, b, size=draws) * mrr * mult
        arms.append({
            "action": "EXPLOIT",
            "label": app.get("name") or lbl,
            "niche_label": lbl,
            "posterior_odds": round(a / (a + b), 3),
            "if_works_mrr": round(mrr, 0),
            "marginal_mult": round(mult, 2),
            "expected_sprint_ev": round(float(np.mean(samples)), 1),
            "inputs": {
                "installs": int(installs),
                "reviews": reviews,
                "sprints_spent": sprints,
                "d7_activation_pct": d7_val,
            },
            "reason": reason,
            "_samples": samples,
        })

    # Pick up to 2 best untested niches (prefer Safe Entry, then highest rank)
    lane_ord = {"safe_entry": 0, "early_wave": 1, "caution": 2}
    cands = [n for n in (untested_niches or []) if _sig(n.get("label") or "") not in live_sigs]
    cands.sort(key=lambda n: (lane_ord.get((n.get("metrics") or {}).get("lane") or "caution", 2), (n.get("ev") or {}).get("rank") or 999))
    for n in cands[:2]:
        e = n.get("ev") or {}
        m = n.get("metrics") or {}
        base_p = float(e.get("odds_p50") or 0.05)
        # Conservative execution lift when applying v6.0 2-3 shelves + Free-start (+ beachhead if active)
        exec_boost = 1.45 * (1.35 if has_beachhead else 1.0)
        p_eff = float(np.clip(base_p * exec_boost, 0.03, 0.22))
        # High-variance Beta prior (k=6) preserves Gittins/Thompson exploration bonus for wide-upside shots!
        a = max(0.3, p_eff * 6.0)
        b = max(1.0, (1.0 - p_eff) * 6.0)
        mrr = float(e.get("if_works_mrr_p50") or default_mrr)
        samples = rng.beta(a, b, size=draws) * mrr
        lane = m.get("lane") or "caution"
        b_tier = m.get("buildability") or "MEDIUM"
        arms.append({
            "action": "EXPLORE",
            "label": n["label"],
            "niche_label": n["label"],
            "posterior_odds": round(p_eff, 3),
            "if_works_mrr": round(mrr, 0),
            "marginal_mult": 1.0,
            "expected_sprint_ev": round(float(np.mean(samples)), 1),
            "inputs": {"lane": lane, "buildability": b_tier, "rank": e.get("rank")},
            "reason": (
                f"Untested #{e.get('rank', '?')} {lane.replace('_', ' ')} niche ({b_tier.lower()} build) — "
                + ("warm cross-promo from your active beachhead." if has_beachhead else "high exploration upside as a Free Beachhead shot.")
            ),
            "_samples": samples,
        })

    if not arms:
        return {
            "platform": platform,
            "recommendation": "EXPLORE",
            "headline": "Run a marketplace scan first to populate fresh exploration candidates.",
            "arms": [],
            "honesty_note": "Thompson Sampling balances polishing live apps vs shipping fresh shots under uncertainty.",
        }

    mat = np.vstack([arm["_samples"] for arm in arms])
    winners = np.argmax(mat, axis=0)
    for i, arm in enumerate(arms):
        arm["win_share"] = round(float(np.mean(winners == i)), 3)
        del arm["_samples"]

    arms.sort(key=lambda x: (-x["win_share"], -x["expected_sprint_ev"]))
    top = arms[0]
    headline = (
        f"EXPLOIT “{top['label']}” ({top['win_share']*100:.0f}% Thompson win share) — spend the next 2 weeks growing this live app before starting another."
        if top["action"] == "EXPLOIT"
        else f"EXPLORE “{top['label']}” ({top['win_share']*100:.0f}% Thompson win share) — shipping this fresh shot beats extra polish on stalled apps."
    )
    return {
        "platform": platform,
        "has_beachhead": has_beachhead,
        "recommendation": top["action"],
        "winner_label": top["label"],
        "headline": headline,
        "arms": arms,
        "honesty_note": (
            "Decision-theoretic heuristic (3,000 Beta-Bernoulli Thompson Sampling draws). "
            "Prevents both premature abandonment near the 3-review cliff and sunk-cost polishing of stalled apps — not a guaranteed forecast."
        ),
    }
