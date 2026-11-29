# Opportunity Engine

Paste a marketplace URL. The engine pulls **every listing in scope**, groups the listings into niches, kills any niche that fails a hard gate, and ranks the rest by a **conservative (P25) estimate of month-12 MRR** from a Monte Carlo simulation. Each top niche gets the incumbents' complaint themes, a wedge, and a 14-day validation test with a kill criterion set in advance.

No LLM produces a score. If an LLM is enabled, it only reads review text.

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000       # UI at http://localhost:8000
.venv/bin/python -m app.cli https://wordpress.org/plugins/ --json out.json   # headless
.venv/bin/python -m pytest -q tests
```

Optional: `export GEMINI_API_KEY=...` turns on LLM grouping of negative reviews into specific unmet needs.

## Supported inputs (measured data only)

| Platform | URLs | Demand | Momentum |
|---|---|---|---|
| wordpress.org | `/plugins/`, `/plugins/tags/<t>/`, `/plugins/search/<q>/`, `/plugins/browse/<x>/` | active installs | last-90 vs prior-90-day downloads, relative to the platform median |
| Apify Store | `/store`, `/store?search=<q>`, `/store/categories/<c>` | 30-day unique users | 30d/90d and 7d/30d user ratios, relative to the platform median |

Any other URL is rejected on purpose. A guess from an LLM alone would bring back the false precision this tool exists to remove. The next adapters to build are Chrome Web Store, Shopify App Store, and Amazon (via Keepa).

## Pipeline

```
URL → router → adapter (bulk public API) → TF-IDF + k-means niches → measure → gates
    → Monte Carlo EV + rank stability → review mining (top niches) → playbook → snapshot
```

| Module | Role |
|---|---|
| `app/adapters/*` | Bulk ingestion, download trends, reviews feed |
| `app/niches.py` | Clustering, with platform and scope stopwords; computes cohesion to catch catch-all clusters |
| `app/metrics.py` | Listing status (quality/mixed/unproven/weak/abandoned), displaceable demand, concentration, momentum, platform risk, gates, flags |
| `app/ev.py` | Multiplicative month-12 MRR; shared vs niche-specific draws; P10/P25/P50/P90; top-3 stability |
| `app/reviews.py` | Complaint lexicon over 1–3★ reviews (+ optional LLM grouping); structural gap evidence |
| `app/store.py` | SQLite: listing snapshots (measured growth on repeat runs), runs, logged outcomes |
| `app/config.py` | **Every assumption and threshold**, all of it refittable |

## Known limitations (be honest about these)

- **Monetization parameters are assumptions** (conversion, ARPU, revenue per user, ramp). They widen the EV ranges. Because they're shared across niches, they barely change the *ranking*. Absolute dollar figures stay uncalibrated until outcomes are logged.
- **Entrant capture** = 1/(effective competitors + 2). This is a base-rate heuristic and the main thing a backtest should refit.
- wordpress.org installs are rounded into buckets. Download trends include update downloads, which is why they're normalized to the platform median.
- Apify has no public review text, so its gaps are structural (ratings, maintenance notices, unrated share) rather than complaint themes.
- Clustering is TF-IDF. Loose clusters get flagged and their confidence downgraded, but the result still needs a human sanity check.

## Calibration loop (next)

1. Run the same scopes weekly. Snapshots turn into measured growth (`snapshot_growth`).
2. Log the 14-day test results from the UI (**Passed / Killed**). These are stored in `outcomes`.
3. Backtest: re-score from historical data (Wayback Machine store pages, Keepa history), then refit `ENTRANT_CAPTURE_SPREAD`, the ramp, and the gate thresholds against what actually grew.
