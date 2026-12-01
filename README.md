# Opportunity Engine (`v10.1` — Red-Team Hardened)

> **Start here for the full strategy, empirical findings, red-team lessons, and next-iteration playbook:** read **[`HANDBOOK.md`](./HANDBOOK.md)**.

Opportunity Engine combines two strictly isolated layers to maximize a solo builder's odds of reaching recurring B2B cash flow (`$2k–$5k+/mo` with `₹0` upfront):

1. **Zero-Mirage Cross-CRM Arbitrage & Wounded Incumbents Radar (`v9–v10.1`):** Cross-references **HubSpot (`2,777` apps + exact live company installs + exact `pricingPlans` dollar tiers)** against **100% of Zoho CRM (`1,255` extensions, India-native payouts)**, **Pipedrive (`546` apps)**, **567 official Pipedrive KB docs** (catching Native-Feature Mirages automatically), and **live Zoho Community buyer-pain threads** — stripping out `FREE ONLY` loss-leaders, multi-app credit bundles, Pipedrive SDK gaps, and one-time churn traps.
2. **Single-Store Bayesian EV & Scientific Validation Engine (`v1–v8`):** Paste a marketplace URL (**HubSpot**, **Atlassian Cloud**, **WordPress**, or **Apify**). Every listing is pulled, clustered into niches, hard-gated, and ranked by **conservative P25 expected MRR = measured newcomer breakout odds × displaced winner demand**, backed by a 6-test accuracy battery (`T1–T6`), **Persona Mini-Suites**, **Launch & Cold-Start Auditor**, **Reverse-SaaS & Partner Co-Sell Kit**, **hash-locked 14-day tests**, and a **Thompson Sampling** Exploit-vs-Explore sprint allocator.

No LLM produces a score. If an LLM is enabled, it only reads review text.

## Quickstart

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000       # UI at http://localhost:8000
.venv/bin/pytest -q                              # 81/81 unit & API tests
.venv/bin/python -m app.cli https://ecosystem.hubspot.com/marketplace/apps --json out.json
```

All marketplace crawls (`HubSpot`, `Zoho CRM`, `Pipedrive`, `Pipedrive KB`, `Atlassian Cloud`) are cached locally in `data/` (git-ignored). HubSpot exact `pricingPlans` are cached 30 days.

Optional: `export GEMINI_API_KEY=...` turns on LLM grouping of negative reviews into specific unmet needs.

## Supported inputs (measured data only)

| Platform | URLs | Demand | Momentum | Entrant frame |
|---|---|---|---|---|
| wordpress.org | `/plugins/`, `/plugins/tags/<t>/`, `/plugins/search/<q>/`, `/plugins/browse/<x>/` | active installs | last-90 vs prior-90-day downloads, relative to the platform median | the full directory (`browse=new`), which includes every failure |
| Apify Store | `/store`, `/store?search=<q>`, `/store/categories/<c>` | 30-day unique users | 30d/90d and 7d/30d user ratios, relative to the platform median | the full store (~122k actors); `createdAt` for the top 10 + a weighted random sample of ≤150 per niche via the public actor API |
| Atlassian Cloud Marketplace | `marketplace.atlassian.com/`, `?product=jira`, `?product=confluence`, `?query=<q>`, `/categories/<c>` | active company installs | Cloud version cadence & review activity (flag when flat) | the full Cloud marketplace (~7,870 apps); true launch date = min(oldest all-hosting version, oldest review) for top 10 + weighted sample of ≤60 per niche, plus measured 25-seat monthly USD prices and 1–3★ reviews |

Any other URL is rejected on purpose.

## Method (v5)

```
URL → adapter → TF-IDF + k-means niches → measure → stage-1 gates
    → entrant cohorts (full frame, newcomers only, age-standardised O/E) → closed / white-space gates
    → temporal backtest picks shrinkage k → Monte Carlo EV (measured pricing where available) → reviews → playbook → snapshot
```

1. **Gates (non-compensatory).** A niche is killed if any of these apply:
   - too small or shrinking (crowding/saturation is a soft warning flag, not a hard kill, after T3b proved crowded niches still produce winners)
   - a **builder-profile** block: needs payments, banking or licensing that a solo builder with no capital lacks
   - led (≥50% share) by the official product of the brand the niche integrates with
2. **Entrant track record.**
   - Every listing added 3–24 months ago is assigned to a niche with the fitted text model. Success means ≥1,000 installs (WordPress), ≥100 monthly users (Apify), or ≥100 company installs (Atlassian Cloud).
   - **Newcomers only.** Entrants from the platform owner, or from authors who already had an established listing, are excluded. They launch into an existing user base, and you won't.
   - Each niche gets **observed vs. expected** successes, where "expected" uses the platform rate for each entrant's age. Young entrants haven't had time to grow, so raw rates would flatter niches with older entrants.
3. **Closed / White space.**
   - **Closed:** an average niche would have produced ≥3 successes (P(0) ≈ 5%), but this one produced none. The niche is gated.
   - **White space:** above-median demand with fewer than 5 recent entrants. The niche passes, flagged, with lower confidence. Check it for hidden barriers first.
4. **Backtest.** The 2–4-year-old cohort's O/E predicts which recent entrants succeed, compared with an age-only baseline. The same holdout picks the Gamma-prior shrinkage strength `k`. If no `k` beats the baseline, a strong prior is used and the UI says that niche odds aren't trusted.
5. **EV.** P(traction) = (rate for a 1–2-year-old entrant) × the niche's O/E multiplier (Gamma posterior). Payoff = demand actually reached by the niche's own winners (if ≥3), else by platform-wide winners, capped by displaceable demand. Expected MRR = P × payoff × momentum^0.5 × revenue/unit × durability. Niches are ranked by the P25. Odds and "MRR if it works" are also shown separately.
6. **Size-bias diagnostic.** Reports corr(log demand, ranking). v1 scored 0.76–0.91, so it was ranking market size. v2 scores 0.31 on wordpress.org and 0.66 on Apify. On Apify that's almost all payoff (bigger niches' winners reach more users); odds alone correlate 0.29.

| Module | Role |
|---|---|
| `app/adapters/*` | Bulk ingestion, full WP directory / Apify store / Atlassian Cloud marketplace, download trends, reviews feeds, real Atlassian pricing |
| `app/niches.py` | Clustering, plus `NicheModel.assign` for out-of-sample listings |
| `app/cohorts.py` | Entrant cohorts, newcomer filter, age-standardised O/E, temporal backtest, choice of `k` |
| `app/metrics.py` | Listing status, displaceable demand, momentum, platform risk, gates (incl. builder, closed, white space) |
| `app/ev.py` | Odds × payoff Monte Carlo; size-bias diagnostic |
| `app/reviews.py` | Complaint lexicon over 1–3★ reviews (+ optional LLM grouping); structural gap evidence |
| `app/store.py` | SQLite: snapshots, runs, outcomes, tests, frame snapshots, forecast ledger, metadata cache |
| `app/calibration.py` | Bayesian test updating, personal calibration multiplier, kill pivots |
| `app/validate.py` | Accuracy test battery: T1 synthetic, T2 placebo (200×), T4 seed stability, T5 live audit, T6 ledger |
| `app/timetravel.py` | T3/T3b WordPress time machine (Wayback Nov 2024 → real Nov 2025 newcomer outcomes vs baselines) |
| `app/clock.py` | Freezable clock so the real pipeline runs cleanly "as of" a past date |
| `app/config.py` | **Every assumption and threshold** |

## Accuracy battery (v4–v5)

```bash
.venv/bin/python -m app.validate              # T1, T2, T4, T5, T6 -> data/validate.json
.venv/bin/python -m app.validate --timetravel # also runs T3/T3b WordPress time machine
```

- **T1 Known-answer:** synthetic 30-niche marketplace with planted odds and payoffs.
- **T2 Placebo:** shuffles niche history 200× on real WordPress data; false-positive "skill" rate must stay ≤ 10%.
- **T3/T3b Time machine:** rebuilds wordpress.org as of Nov 2024 from Internet Archive snapshots (`browse/popular/page/1..50` + pre-T0 recent indie winners), runs the frozen engine, and scores against real newcomers added Nov 2024–Nov 2025 vs simple baselines (demand only, high demand ÷ quality competitors, Dawes equal-weight, random). If a simple rule beats the engine, it becomes the default ranking.
- **T4 Seed stability:** 5 clustering seeds; flags top-10 niches that appear in < 3/5 seeds as `unstable`.
- **T5 Live data audit:** 30 random listings re-fetched live; requires ≥ 95% field match.
- **T6 Forward forecast ledger:** monthly hash-locked snapshot of top picks, due for scoring at 6 and 12 months.

## Research upgrades (v4–v5)

- **Weitzman (1979) Pandora's box (`test_next_rank`):** ranks niches by reservation value using zero-cash slot opportunity cost so wide-upside niches move ahead of dull safe ones.
- **Measured platform-owner effect (Foerderer et al. 2018 vs Wen & Zhu 2019):** before-vs-after newcomer success around owner entries; durability is only cut if the store's data shows harm.
- **Murphy (1973) Brier decomposition:** separates calibration error (reliability) from niche separation (resolution).
- **Sale value:** Acquire.com Jan 2026 median 3.9× annual profit (assumption).
- **Atlassian Cloud measured pricing + Connect EOL (v5):** pulls live 25-seat monthly USD prices per niche instead of guessing, flags niches where legacy Connect apps (EOL Jan 2027) hold ≥15% share, and uses `min(oldest all-hosting version, oldest review)` so Forge migrations can't masquerade as newcomers.
- **Empirical Playbook hygiene & diagnostics (v5.1):** collapses duplicate clusters (Szymkiewicz–Simpson / centroid cosine), gates `< 3` independent publishers, adds `Safe Entry` / `Caution` / `Early-Wave Watchlist` lanes (monopoly, Page-1 24m newcomer %, clone density, host absorption), replaces coarse age buckets with PAVA isotonic current-status regression, separates paid-only entrant odds from free attention, adds publisher-clustered bootstrap + Log-Loss + `Calibrated`/`Ranking-Only` stamp, filters external-wall reviews & extracts strict verified workarounds above plain complaints, and adds `min_sample` (`Inconclusive`) + personal `p_user` Brier tracking to the locked test contract.

## Known limitations (be honest about these)

- **The backtest is weak, and it's reported per run (out-of-sample, 90% niche & publisher-bootstrap CI + Log-Loss + Murphy split, stamped `Ranking-Only` unless both Brier and Log-Loss beat naive by ≥0.005).**
- **Apify base rate (2.6%) is for the areas you can enter.** Crowded categories hidden by the 19 Nov 2026 Store search change are removed before odds are measured.
- **Absolute dollar figures are low and uncalibrated.** They're the expected value for an *average newcomer*, including hobby plugins. A deliberate entrant who runs the validation test should do better.
- **Exit multiples (and WP/Apify monetization) are assumptions.** Atlassian uses live 25-seat pricing per niche, while paid-site conversion share and exit multiples remain assumptions.
- **Zero cash:** every validation playbook uses free channels only (no ads, no paid tools).

## Test loop

1. On a ranked niche, press **Start 14-day test**. Edit and lock the pre-registered card (hashed), including minimum qualified sample and your pre-test odds (`p_user`).
2. On the deadline, enter the result and sample reached in **My tests**. Below the minimum sample → `inconclusive` (doesn't corrupt niche odds); otherwise pass/kill comes strictly from the locked pass mark.
3. For passes, record later whether the niche reached traction. Killed tests suggest up to 2 adjacent niches.
4. Each result updates the niche's odds via Bayes' rule. After 8 passed and followed-up tests, a shrunk personal multiplier calibrates the engine for *you*.
