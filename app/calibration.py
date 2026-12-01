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
