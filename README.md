# Opportunity Engine

Paste a marketplace URL. The engine pulls **every listing in scope** and groups the listings into niches. It kills any niche that fails a hard gate. It then ranks the rest by **expected MRR = measured odds that a newcomer breaks through × what recent winners there actually reached**, using the P25 (a conservative low-end case) of a Monte Carlo simulation. Each top niche gets:

- its entrant track record and the recent winners to copy
- the incumbents' complaint themes
- a wedge
- a 14-day validation test with a kill criterion set in advance

No LLM produces a score. If an LLM is enabled, it only reads review text.

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000       # UI at http://localhost:8000
.venv/bin/python -m app.cli https://wordpress.org/plugins/ --json out.json   # headless
.venv/bin/python -m pytest -q tests
```

The first run per platform crawls the full catalogue (wordpress.org ~80k plugins, ~2 min; Apify ~122k actors + creation dates, ~7 min). Crawls are cached for 7 days in `data/`.

Optional: `export GEMINI_API_KEY=...` turns on LLM grouping of negative reviews into specific unmet needs.

## Supported inputs (measured data only)

| Platform | URLs | Demand | Momentum | Entrant frame |
|---|---|---|---|---|
| wordpress.org | `/plugins/`, `/plugins/tags/<t>/`, `/plugins/search/<q>/`, `/plugins/browse/<x>/` | active installs | last-90 vs prior-90-day downloads, relative to the platform median | the full directory (`browse=new`), which includes every failure |
| Apify Store | `/store`, `/store?search=<q>`, `/store/categories/<c>` | 30-day unique users | 30d/90d and 7d/30d user ratios, relative to the platform median | the full store (~122k actors); `createdAt` for the top 10 + a weighted random sample of ≤150 per niche via the public actor API |

Any other URL is rejected on purpose.

## Method (v2)

```
URL → adapter → TF-IDF + k-means niches → measure → stage-1 gates
    → entrant cohorts (full frame, newcomers only, age-standardised O/E) → closed / white-space gates
    → temporal backtest picks shrinkage k → Monte Carlo EV → reviews → playbook → snapshot
```

1. **Gates (non-compensatory).** A niche is killed if any of these apply:
   - too small, shrinking, or saturated by quality incumbents
   - a **builder-profile** block: needs payments, banking or licensing that a solo builder with no capital lacks
   - led (≥50% share) by the official product of the brand the niche integrates with
2. **Entrant track record.**
   - Every listing added 3–24 months ago is assigned to a niche with the fitted text model. Success means ≥1,000 installs (WordPress) or ≥100 monthly users (Apify).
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
| `app/adapters/*` | Bulk ingestion, the full WP directory, download trends, the reviews feed, Apify actor details |
| `app/niches.py` | Clustering, plus `NicheModel.assign` for out-of-sample listings |
| `app/cohorts.py` | Entrant cohorts, newcomer filter, age-standardised O/E, temporal backtest, choice of `k` |
| `app/metrics.py` | Listing status, displaceable demand, momentum, platform risk, gates (incl. builder, closed, white space) |
| `app/ev.py` | Odds × payoff Monte Carlo; size-bias diagnostic |
| `app/reviews.py` | Complaint lexicon over 1–3★ reviews (+ optional LLM grouping); structural gap evidence |
| `app/store.py` | SQLite: snapshots, runs, outcomes, Apify actor-metadata cache |
| `app/config.py` | **Every assumption and threshold** |

## Known limitations (be honest about these)

- **The backtest is weak, and it's reported per run (v3: out-of-sample, with a 90% niche-bootstrap CI).**
  - wordpress.org: out-of-sample Brier skill −0.001 (90% CI −0.006…+0.002) on ~5.7k newcomers. AUC is 0.80 vs 0.78 for age only (lift CI just above 0). Niche history ranks entrants slightly better but doesn't improve calibrated odds, so odds are not shrunk with a tuned k. (v2's +0.003 was in-sample.)
  - Apify: Brier skill −0.007 (CI −0.014…−0.001) on only 289 old entrants in 5 niches. There's no skill, so odds are shrunk hard to the platform rate.
- **Apify base rate (2.6%) is for the areas you can enter.** Crowded categories hidden by the 19 Nov 2026 Store search change are removed before odds are measured. Including them gave 8.0% in v2, because historically those were the easy wins.
- **Slight leak in the backtest:** the old cohort's success is judged on *current* installs, not on installs at the time. This is level-adjusted, so only discrimination between niches is tested.
- **Absolute dollar figures are low and uncalibrated.** They're the expected value for an *average newcomer*, including hobby plugins. A deliberate entrant who runs the validation test should do better. The test loop measures by how much.
- **Monetization parameters are assumptions** (conversion, ARPU, revenue per user). They're shared across niches, so they barely change the ranking.
- **Apify:** search is capped at 100 results (and since Nov 2026, `sortBy` is ignored and `stats` fields may be missing), so the full store is crawled and coverage is reported. Missing 30-day users are filled from the 7- and 90-day figures. Listings with no usage data are dropped, not counted as zero. `createdAt` is sampled (inverse-probability weighted). Apify has no public review text.
- **Platform-owner hazard** uses a fixed durability cut (0.5–1.0, an assumption) when the owner shipped in the niche in the last 2 years or has it on its public roadmap.
- **The "established author" test** uses current demand to judge establishment at launch time, which is approximate.
- Clustering is TF-IDF. Loose clusters are flagged and their confidence downgraded.

## Test loop (v3)

1. On a ranked niche, press **Start 14-day test**. You get a pre-filled card with a theory, a hypothesis, one metric, a pass mark, and a deadline. Edit it, then lock it. The card is hashed, so any later edit shows up as "edited!".
2. On the deadline, enter the number in **My tests**. The verdict comes from the locked pass mark.
3. For passes, record later whether the niche reached traction. Killed tests suggest at most 2 adjacent niches from the same run.
4. Each result updates the niche's odds with Bayes' rule, using `TEST_LIKELIHOOD` (an assumption: P(pass | real) = 0.8, P(pass | not real) = 0.3). After 8 passed and followed-up tests, a shrunk personal multiplier corrects the engine's optimism for *you*. Only passes are ever followed up (kills never show traction), so the multiplier measures P(traction | pass).
5. Monthly full-catalogue snapshots measure newcomer odds after the Apify rule change directly. The data is readable after ~180 days.
