"""Scientific test loop: pre-registered tests, Bayesian updating, personal calibration.

Evidence: Camuffo, Cordova, Gambardella & Spina (2020, Management Science) and Camuffo,
Gambardella et al. (2024, SMJ): across RCTs with ~875 startups, founders trained to
state a theory, derive a falsifiable hypothesis, test it rigorously and update kill bad
ideas sooner, make 1-2 focused pivots instead of 0 or many, and earn more revenue.

What the numbers mean here:
* p_engine  = the engine's odds that a newcomer in this niche reaches traction (1-2 years).
* A 14-day test is noisy evidence about that. Bayes with likelihoods
  P(pass | would succeed) and P(pass | would fail) gives the updated odds. The likelihoods
  are ASSUMPTIONS (config.TEST_LIKELIHOOD) until your own record can check them.
* Selection bias, stated plainly: killed ideas never get a chance to show traction, so
  P(pass | would fail) can't be measured from your record. What CAN be measured is
  P(traction | pass): passed tests with a 6-12-month traction follow-up. Once there are
  enough, a personal multiplier (observed / predicted, Gamma-shrunk toward 1) corrects
  the post-pass odds. Same shrinkage design as the niche O/E multipliers.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from . import config, store


def bayes(p: float, passed: bool, a: Optional[float] = None, b: Optional[float] = None) -> float:
    """Posterior P(success) after one test. a = P(pass|success), b = P(pass|fail)."""
    a = config.TEST_LIKELIHOOD["pass_if_success"] if a is None else a
    b = config.TEST_LIKELIHOOD["pass_if_fail"] if b is None else b
    p = min(max(p, 1e-6), 1 - 1e-6)
    if passed:
        return p * a / (p * a + (1 - p) * b)
    return p * (1 - a) / (p * (1 - a) + (1 - p) * (1 - b))


def personal_multiplier(tests: list[dict], prior_strength: float = 2.0) -> dict:
    """Observed traction among PASSED, followed-up tests vs. what the posterior predicted."""
    fu = [t for t in tests if t["status"] == "pass" and t.get("traction") is not None]
    pred = sum(bayes(t["p_engine"], True) for t in fu)
    obs = sum(int(t["traction"]) for t in fu)
    active = len(fu) >= config.CALIBRATION_MIN_FOLLOWUPS
    mult = (obs + prior_strength) / (pred + prior_strength) if fu else 1.0
    return {"followups": len(fu), "observed": obs, "predicted": round(pred, 2),
            "multiplier": round(mult, 2) if active else 1.0, "raw_multiplier": round(mult, 2),
            "active": active, "needed": config.CALIBRATION_MIN_FOLLOWUPS}


def niche_posterior(tests: list[dict], label: str, platform: str, cal: dict) -> Optional[dict]:
    """Sequential update over every closed test on this niche (oldest first)."""
    mine = sorted((t for t in tests if t["niche_label"] == label and t["platform"] == platform),
                  key=lambda t: t["created_ts"])
    if not mine:
        return None
    p0 = mine[0]["p_engine"]
    p = p0
    steps = []
    for t in mine:
        if t["status"] in ("pass", "kill"):
            p = bayes(p, t["status"] == "pass")
            if t["status"] == "pass":
                p = min(0.95, p * cal["multiplier"])
            steps.append({"test_id": t["id"], "result": t["status"], "odds_after": p})
    return {"prior": p0, "posterior": p, "steps": steps}


def pivots(test: dict) -> list[dict]:
    """After a kill: at most MAX_PIVOTS_SUGGESTED adjacent niches from the same run (keyword overlap),
    which passed every gate. Focused pivots, not a fresh random pick."""
    run = store.get_run(test["run_id"]) if test.get("run_id") else None
    if not run:
        return []
    kw = set(test.get("niche_keywords") or [])
    words = {w for k in kw for w in k.split()}
    out = []
    for n in run.get("ranked", []):
        if n["label"] == test["niche_label"]:
            continue
        nk = set(n.get("keywords") or [])
        nw = {w for k in nk for w in k.split()}
        jac = len(words & nw) / len(words | nw) if (words | nw) else 0.0
        if jac > 0:
            out.append({"label": n["label"], "overlap": round(jac, 2), "rank": n["ev"].get("rank"),
                        "odds": n["ev"].get("odds_p50"), "if_works": n["ev"].get("if_works_mrr_p50")})
    out.sort(key=lambda d: (-d["overlap"], d["rank"] or 999))
    return out[: config.MAX_PIVOTS_SUGGESTED]


def default_card(platform: str, niche: dict) -> dict:
    """Pre-filled hypothesis card from the run (operator edits before locking)."""
    metric, thr = config.KILL_METRIC[platform]
    s_metric, min_s = config.TEST_MIN_SAMPLE[platform]
    pb = niche.get("playbook") or {}
    m = niche.get("metrics") or {}
    wedge = (pb.get('wedge') or 'Build a clearly better product').rstrip('.')
    theory = (f"{m.get('underserved_share', 0):.0%} of this niche's demand sits on weak, abandoned or unproven "
              f"listings, so users are open to switching. Plan: {wedge[0].lower() + wedge[1:]}.")
    p_eng = (niche.get("ev") or {}).get("odds_p50")
    return {"theory": theory,
            "hypothesis": f"If I ship the wedge and put it in front of the niche, I get ≥ {thr:g} {metric}.",
            "metric": metric, "threshold": thr,
            "sample_metric": s_metric, "min_sample": min_s,
            "p_user": round(float(p_eng), 3) if p_eng is not None else None,
            "ship_plan": "Tomorrow 9:00 AM — scaffold the minimal MVP and publish the first working build.",
            "est_hours": 12.0,
            "deadline": (date.today() + timedelta(days=config.TEST_DAYS)).isoformat()}


def camuffo_next_action(status: str, failure_cause: Optional[str]) -> Optional[str]:
    """Camuffo et al. (2024 SMJ) + Tetlock discrepancy attribution + arXiv:2608.23771v1 silent-exit guide."""
    if status == "pass":
        return ("6-month silent-exit checkpoint (arXiv:2608.23771v1): median failing B2B app peaks at ~8 installs "
                "and dies silently by week 68. Target >15–25 active installs by Day 90–180 or pivot cleanly.")
    if status == "inconclusive":
        return "Underpowered distribution — do NOT kill the niche yet. Fix reach to hit min sample on the same MVP."
    if status != "kill":
        return None
    mapping = {
        "market": "Market / Assumption miss → Terminate this niche cleanly; move to the next Tier A Safe Entry contender.",
        "wedge": "Product / Wedge miss → Keep the niche, pivot to Wedge #2 from Buyer-intent & 3 wedges (1–2 targeted pivots max).",
        "distribution": "Distribution miss → Keep the MVP, re-test on a higher-intent channel (live JAC/community threads or direct outreach).",
        "execution": "Execution / Bug miss → Fix the core UX/onboarding blocker and run one clean re-test before terminating.",
        "chance": "Noisy / Small-sample miss → Only re-test if new buyer pull appears; otherwise move on.",
    }
    return mapping.get((failure_cause or "").lower(), "Pick a discrepancy cause above (or inspect nearby pivots) to decide: 1 focused pivot vs clean kill.")


def blattberg_hoch_blend(ranked: list[dict], blind_scores: dict[str, int]) -> dict:
    """Blattberg & Hoch (1990 Management Science): 50% quantitative model + 50% unanchored human score.

    Also surfaces Model-vs-Human exceptions (Fügener et al. 2021) where |model - human| >= 0.45.
    """
    if not ranked or not blind_scores:
        return {"items": [], "disagreements": []}
    n_tot = len(ranked)
    denom = max(n_tot - 1, 1)
    items = []
    disagreements = []
    for n in ranked:
        lbl = n.get("label")
        if lbl not in blind_scores:
            continue
        raw_h = max(1, min(5, int(blind_scores[lbl])))
        rank = int((n.get("ev") or {}).get("rank") or n_tot)
        e_score = 1.0 - (rank - 1) / denom
        h_score = (raw_h - 1) / 4.0
        blended = 0.5 * e_score + 0.5 * h_score
        gap = h_score - e_score
        flag = None
        if gap >= 0.45:
            flag = "Human high / Model low — verify hidden trap before building"
        elif gap <= -0.45:
            flag = "Model high / Human low — inspect why your gut rejected it"
        row = {
            "label": lbl,
            "rank": rank,
            "lane": (n.get("metrics") or {}).get("lane"),
            "blind_score": raw_h,
            "model_pct": round(e_score, 3),
            "human_pct": round(h_score, 3),
            "blend_score": round(blended, 3),
            "disagreement": flag,
        }
        items.append(row)
        if flag:
            disagreements.append(row)
    items.sort(key=lambda r: (-r["blend_score"], r["rank"]))
    return {"items": items, "disagreements": disagreements}


def _binom_tail(n: int, k: int, p: float) -> float:
    """Exact P(Binomial(n, p) >= k) using stdlib math.comb (zero external deps)."""
    import math
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    p = min(max(p, 1e-9), 1.0 - 1e-9)
    q = 1.0 - p
    return sum(math.comb(n, i) * (p ** i) * (q ** (n - i)) for i in range(k, n + 1))


def test_power_evsi(p_prior: float, if_works_mrr: float, threshold: float, min_sample: Optional[float],
                    p_winner_conv: float = 0.10, p_dud_conv: float = 0.02) -> dict:
    """Exact Beta-Binomial statistical power, posterior odds swing, and EVSI for a 14-day test."""
    p0 = min(max(float(p_prior or 0.05), 0.005), 0.95)
    payoff = max(float(if_works_mrr or 0.0), 0.0)
    k = max(1, int(round(float(threshold or 1))))
    n = int(round(float(min_sample))) if (min_sample is not None and float(min_sample) > 0) else 0
    if n < k:
        return {
            "status": "invalid" if n > 0 else "no_sample",
            "verdict": "WEAK / NOISY",
            "power": None, "false_positive": None,
            "post_if_pass": None, "post_if_kill": None, "evsi_mrr": 0.0,
            "note": "Set a minimum qualified sample (≥ pass mark) so we can check test power.",
        }
    n_cap = min(n, 500)
    k_cap = min(k, n_cap)
    # Use realistic B2B trial/install conversion rates (10% real winner vs 2% dud),
    # adapting downward only for high-traffic funnels (implied < 5%) — never inflate for tiny n.
    implied = k_cap / n_cap
    p_win = p_winner_conv if implied >= 0.05 else max(0.015, implied * 1.5)
    p_dud = p_dud_conv if implied >= 0.05 else max(0.002, p_win * 0.20)
    power = _binom_tail(n_cap, k_cap, p_win)
    fp = _binom_tail(n_cap, k_cap, p_dud)
    post_pass = bayes(p0, True, a=max(power, 1e-4), b=max(fp, 1e-4))
    post_kill = bayes(p0, False, a=min(power, 1 - 1e-4), b=min(fp, 1 - 1e-4))
    # EVSI: value of deciding to commit a full 60-day build only if the test passes (opportunity hurdle = 15% of payoff)
    p_test_pass = p0 * power + (1.0 - p0) * fp
    hurdle = payoff * 0.15
    ev_no_test = max(0.0, p0 * payoff - hurdle)
    ev_with_test = p_test_pass * max(0.0, post_pass * payoff - hurdle) + (1.0 - p_test_pass) * max(0.0, post_kill * payoff - hurdle)
    evsi = max(0.0, ev_with_test - ev_no_test)
    if n >= 25 and power >= 0.65 and fp <= 0.15:
        verdict = "STRONG TEST"
        note = f"Good separation: a real winner ({p_win:.0%} conv) passes {power:.0%} of the time vs {fp:.1%} for a dud ({p_dud:.1%})."
    elif n < 20 or power < 0.45 or fp > 0.25:
        verdict = "WEAK / NOISY"
        note = f"Underpowered or noisy (n={n}): raise min sample or lower pass mark ({k}) to avoid false kills."
    else:
        verdict = "MODERATE"
        note = f"Usable signal: winner passes {power:.0%} vs dud {fp:.1%}. Slightly higher min sample tightens separation."
    return {
        "status": "ok",
        "verdict": verdict,
        "power": round(power, 3),
        "false_positive": round(fp, 3),
        "post_if_pass": round(post_pass, 3),
        "post_if_kill": round(post_kill, 3),
        "evsi_mrr": round(evsi, 1),
        "p_winner_assumed": round(p_win, 3),
        "p_dud_assumed": round(p_dud, 3),
        "note": note,
    }


def summary(platform: Optional[str] = None) -> dict:
    tests = store.list_tests(platform)
    cal = personal_multiplier(tests)
    closed = [t for t in tests if t["status"] in ("pass", "kill")]
    first = min((t["created_ts"] for t in tests), default=None)
    out_tests = []
    for t in tests:
        d = dict(t)
        post = niche_posterior(tests, t["niche_label"], t["platform"], cal)
        d["niche_posterior"] = post
        d["pivots"] = pivots(t) if t["status"] == "kill" else []
        d["overdue"] = t["status"] == "open" and t["deadline"] < date.today().isoformat()
        d["next_action"] = camuffo_next_action(t["status"], t.get("failure_cause"))
        out_tests.append(d)
    # Personal Brier calibration over followed-up tests with a locked p_user forecast
    scored = [t for t in tests if t.get("p_user") is not None and t.get("traction") is not None]
    personal_brier = (round(sum((float(t["p_user"]) - float(t["traction"])) ** 2 for t in scored) / len(scored), 4)
                      if scored else None)
    import time
    months = max(1.0, (time.time() - first) / (30.4 * 86400)) if first else None
    return {"tests": out_tests, "calibration": cal,
            "counts": {"open": sum(t["status"] == "open" for t in tests),
                       "pass": sum(t["status"] == "pass" for t in tests),
                       "kill": sum(t["status"] == "kill" for t in tests),
                       "inconclusive": sum(t["status"] == "inconclusive" for t in tests)},
            "pass_rate": (sum(t["status"] == "pass" for t in closed) / len(closed)) if closed else None,
            "personal_brier": personal_brier, "personal_brier_n": len(scored),
            "pace_per_month": round(len(tests) / months, 1) if months else None,
            "likelihoods": config.TEST_LIKELIHOOD}
