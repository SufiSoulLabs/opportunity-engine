# Opportunity Engine — Master Handbook & Next-Iteration Playbook (`v10.1`)

> **Purpose of this document:** Give any future human or AI iteration **100% instant cold-start mastery** of everything we discovered, built, disproved, red-teamed, and froze — **why** we do every step, **how** it works, **why NOT** alternative markets/ideas, and **exactly how to pick up tomorrow morning** to generate recurring B2B cash flow (`$2,000–$5,000+/mo`).

---

## 1. Who We Are & Non-Negotiable Constraints

Every architectural, scientific, and strategic decision in this repository flows from **5 hard builder constraints**:

1. **Solo builder in India** — zero employees, zero sales team, zero agency overhead.
2. **₹0 / `$0` upfront cash** — no paid ads, no `$895/mo` API access fees, no expensive enterprise sandboxes.
3. **AI-assisted 1–2 day MVPs** — engineering build cost is near zero; **picking the right shelf and getting real buyer pull** are the ONLY real bottlenecks.
4. **Target outcome:** Recurring B2B cash flow (`$2k–$5k+/mo` MRR) with low monthly churn (`<3%/mo`), NOT one-off freelance gigs or `$5/mo` consumer toys.
5. **India-friendly B2B payout rails (verified late-2026):**
   - **Zoho Marketplace:** Chennai-headquartered — native Indian developer & INR/GST payouts built in.
   - **Atlassian Cloud Marketplace:** Built-in Merchant of Record (MoR) handles global VAT/sales tax and pays Indian developers directly.
   - **HubSpot & Pipedrive Marketplaces:** External billing via zero-upfront Merchant of Record (**Paddle**, **Dodo Payments**, or **LemonSqueezy**) — works cleanly from India with zero foreign entity required upfront.

---

## 2. Empirical Laws We Proved (and Popular Myths We Disproved)

We did **not** rely on startup Twitter lore. We crawled and analyzed **19,162 real indie newcomers** (`1,976` Atlassian Cloud + `17,186` WordPress.org), **4,578 live B2B CRM apps** (`2,777` HubSpot + `1,255` Zoho CRM + `546` Pipedrive), **567 official Pipedrive KB docs**, and **46 live HubSpot `pricingPlans` schemas**.

### Proven Odds Multipliers (Keep Forever)

| Empirical Law | Measured Proof | Actionable Rule |
|---|---|---|
| **Beachhead Portfolio Step-Function** | On Atlassian Cloud, solo/small publishers (`≤10` apps) with **0 prior apps ≥200 installs** hit 200+ installs only **`0.69%`** (`12/1,738`). Once they have **1 app ≥200 installs**, their next app hits 200+ **`17.65%`** (`42/238`, **`23.75×` adjusted OR**). WordPress replicates **`0.81% → 7.13%` (`8.8×`)**. | Ship a zero-friction **Free Beachhead** (or agency-seeded utility) first to build vendor credibility & cross-install distribution, then sequence **Paid Suite** apps for the **exact same persona**. |
| **Judo Economics (`Gelman & Salop 1983`)** | Attacking niches with a bloated giant leader (`≥5,000` installs) on Atlassian Cloud breaks out **`1.97×` more often** (`5.83%` vs `2.96%`). Giants can't cut prices or simplify UI without cannibalizing enterprise revenue. | Never fear a bloated `$500/mo` giant; undercut their complexity with a focused 1-job wedge. |
| **Team Visibility ($R_0 > 0$, Epidemiology)** | Multi-player team-visible Atlassian apps break out **`2.77×` more often** at ≥200 installs (`4.93%` vs `1.78%`). *(Disproved on WordPress: `1.16%` vs `1.31%` because WP.org bans forced "Powered by" backlinks.)* | Build outputs that get shared with managers, teammates, or clients (dashboards, white-label audit PDFs, deal-stage boards). |
| **Cross-CRM Supply Asymmetry** | HubSpot (`2,777` apps / `300k` firms) has **2.2× more apps** than Zoho CRM (`1,255` / `350k+` firms) and **5.1× more apps** than Pipedrive (`546` / `100k+` firms) — despite sharing the exact same CRM data model (`Contacts, Companies, Deals, Workflows`). | Use **HubSpot** (which publishes exact live company installs + exact dollar `pricingPlans`) as the **Demand Truth Machine**, and harvest empty/weak shelves on **Zoho CRM & Pipedrive**. |
| **Zoho CRM Paid Velocity (2025–2026)** | Across all `1,255` Zoho CRM extensions, **`Productivity`** is **`70%` Paid** with **`39%` (`18/46`) of 2025–26 launches already reviewed**; **`Business`** is **`75%` Paid** with **`45%` (`5/11`) reviewed**. Real 2026 paid micro-utilities hit 5–15 reviews in **6 weeks to 5 months**. | Zoho CRM is NOT a dead store — well-positioned paid B2B utilities gain traction fast with India-native payouts. |
| **SaaS Unit Economics (`MRR = New / Churn`)** | Holding `$3,000/mo` MRR requires **200 SMBs at `$15/mo`** vs **20 Agencies at `$149/mo`**, and a `25%/mo`-churn one-time export tool needs **8× more new signups/month** than a `3%/mo`-churn daily/agency tool. | Favor **high-ARPU (`$49–$199/mo`) daily/monthly recurring agency or RevOps tools** over `$9/mo` one-time utilities. |

### Popular Myths We Empirically Disproved (Never Fall For These!)

- **Myth: "Short, catchy brand names win."** — Tested flat **`~1.0×`** on both Atlassian Cloud and WordPress. Descriptive search-aligned titles (`Brand — Exact Job for Platform`) win discovery.
- **Myth: "Chase the newest enterprise wave (Atlassian JSM / Assets)."** — Newcomers performed **worse (`0.42×`)** there due to entrenched enterprise vendors and compliance barriers.
- **Myth: "Zero rivals in one store = goldmine."** — Inside a single store, `0` apps is usually either **no demand** OR a **Native-Feature Mirage** (the platform already gives it away free!). Only **Cross-Store Triangulation** breaks this trap.
- **Myth: "High HubSpot installs = guaranteed paid demand."** — Red-teaming with `getListingDetailsV3 → pricingPlans` proved **14 of 46** popular HubSpot micro-tools are **`FREE ONLY` loss-leaders** (e.g. Seventh Sense's `Split Test Automation`, `805` free installs) or **10-app credit bundles** (`Integration Glue`, `2–4` reviews each).

---

## 3. Market Selection: WHY These Stores — and WHY NOT Everything Else

### ✅ APPROVED TARGET STORES (The High-Odds B2B Quad)

| Store | Live Catalog | Role in Our System | Why YES |
|---|---:|---|---|
| **HubSpot App Marketplace** | `2,777` apps | **Demand & Pricing Truth Machine** + direct B2B target | Exact live `installCount` + exact `pricingPlans` dollar tiers; unflooded (`300k` paying firms); ~`8–10%` native newcomer breakout (~`2×` Atlassian); rich Solutions Partner ecosystem. |
| **Zoho CRM Marketplace** | `1,255` extensions | **Primary Arbitrage & Wounded-Incumbent Target** | `350k+` companies, **2.2× less crowded than HubSpot**, **India-native INR/GST payouts**, `70%` Paid in Productivity (`39%` recent review rate), thousands of Zoho Implementation Partners, clean v8 read-only REST API. |
| **Pipedrive Marketplace** | `546` apps | **Secondary Arbitrage & Shared-Core Target** | `100k+` sales teams, **5.1× less crowded than HubSpot**, clean REST/OAuth/Panel API, 1-click buyers. *(Constraint: NO 3rd-party custom workflow action blocks — only REST/webhook/panel apps!)* |
| **Atlassian Cloud Marketplace** | `7,871` apps | **Built-in MoR Backup Target** | Built-in India Merchant of Record (`₹0` tax friction), real measured 25-seat pricing, proven empirical backtest signals (Judo `1.97×`, Team Visibility `2.77×`, Beachhead `23.75×`). |

### ❌ REJECTED STORES & CHANNELS (Why NOT Something Else)

| Rejected Avenue | Hard Empirical Reason to Reject |
|---|---|
| **Shopify App Store (cold organic)** | Flooded to **`29,000+` apps**; ~`80%` of 2026 AI-built launches sit at `0` reviews. Brutal CAC unless you already own an audience. |
| **WordPress.org Plugins** | Saturated at **`80,853` plugins** (`1.1%` base breakout rate); forced "Powered by" backlinks banned; high support burden for low ARPU. *(Code still supports pasting WP URLs, removed from hero defaults.)* |
| **Xero App Store** | **Disqualified on March 2026 pricing shift:** charges developers up to **`$895/mo` (`$10,740/yr`)** for core API access — violates our `₹0` upfront constraint. |
| **monday.com Marketplace** | High landlord risk: 2026 SMB retreat + native **`monday Vibe` AI builder** cannibalizes simple utilities. |
| **Zendesk Marketplace** | Gated behind a **`403` Cloudflare anti-bot wall** — excluded (we never bypass anti-bot/CAPTCHA gates). |
| **Apify Store** | **Nov 19, 2026 search rule change** hides new low-usage Actors in crowded categories (social, Google, e-commerce, business data, news) — past newcomer odds no longer apply. |
| **Cold Reddit Scraping** | Public `search.json` returns `403` from remote VMs — excluded (we use official zero-auth **Zoho Community API**, **Atlassian JAC REST**, and **Official KB sitemaps/APIs** instead). |

---

## 4. All Sciences Embedded (`v1.0 → v10.1`) & Red-Team Traps Caught

### Scientific Foundations Built Into the Engine

1. **Statistics & Bayesian Decision Theory** (`cohorts.py`, `ev.py`, `calibration.py`, `validate.py`, `timetravel.py`):
   - Empirical Bayes Gamma-Poisson O/E shrinkage selected via out-of-fold temporal backtests; 4,000-draw Monte Carlo EV ranked by conservative **P25**; Murphy reliability/resolution Brier decomposition; 6-test accuracy battery (**T1** synthetic known-answer, **T2** 200× shuffled placebo, **T3/T3b** Wayback Nov 2024 → Nov 2025 time machine, **T4** ARPACK SVD-LSA seed stability, **T5** live audit, **T6** hash-locked forward forecast ledger); pre-test **Beta-Binomial Power & EVSI**; **Blattberg-Hoch 50/50** human-blind + model blend; hash-locked preregistration cards (`Camuffo et al. 2020/2024`); Gary Klein **Pre-Mortem**; Gollwitzer **If-Then Ship Plans**.
2. **Operations Research & Reinforcement Learning** (`ev.py`, `allocator.py`):
   - **Weitzman Pandora's Box** reservation value (which box to open next when testing costs only 2 weeks of time).
   - **3,000-draw Beta-Bernoulli Thompson Sampling** Exploit-vs-Explore sprint allocator inside `My tests` (tells you mathematically whether to double down on a live app or test a new niche).
3. **Industrial Organization & Game Theory** (`metrics.py`, `launch_optimizer.py`, `arbitrage.py`):
   - **Judo Shield** (`1.97×`), **Late-Mover Contestability**, measured **Platform-Owner Entry Hazard**, and **Local Wounded Incumbents** (`1.0★–3.7★` broken utilities already proving demand & SDK feasibility locally).
4. **Reliability Engineering (FMEA) & Signal Detection Theory** (`arbitrage.py`, `zoho_pipedrive.py`):
   - **3-Way Triangulation:** Measured HubSpot Paid Demand × Target-Store Supply Vacuum × Official KB Native-Feature Mirage Gate (`567` Pipedrive KB articles + Zoho KB API) + Live Zoho Community Pain Pull.
5. **Microeconomics & SaaS Unit Economics** (`arbitrage.py`, `launch_optimizer.py`):
   - **Real Dollar `pricingPlans` Gate** (`$99–$1,250/mo` ARPU weighting; strips `FREE ONLY` loss-leaders & multi-app credit bundles), **Recurring vs. One-Time Churn Classifier**, and **Good-Better-Best Price Anchoring**.
6. **Sociology / Diffusion of Innovations & Behavioral Economics** (`portfolio.py`, `launch_optimizer.py`, `arbitrage.py`):
   - **Agency-Portal Multiplier (`10×–30×` $R_0$)**, **Persona Mini-Suites** (Free Beachhead → Same-Persona Paid Suite), **Day-1 Endowed-Progress Activation**, **Rule 29 Optimal Distinctiveness**, **TOS-Clean 3-Review Cliff**, and **Reverse-SaaS (`$500–$750` paid-first custom v1 + IP-retention clause + Partner 25% rev-share email)**.
7. **Portfolio Theory & Systems Engineering** (`arbitrage.py`):
   - **1-Codebase × 3-CRM Portability (`Read-Only / REST Ready`)** — shipping one clean core across Zoho CRM + Pipedrive + HubSpot turns a ~`25%` single-store shot into ~`50%–55%` per build for ~`+30%` AI coding time.

### The 5 Deadly Red-Team Traps We Caught & Hardened Against (`v10.0–v10.1`)

1. **Native-Feature Mirages:** Pipedrive had `0` apps for `Deal Duplicator`, `DoCurrencies`, `Ultimate Data Export`, and `Workflow Date Calculator` because Pipedrive **already ships all 4 built-in** (`how-can-i-duplicate-a-deal`, `how-is-currency-converted-in-pipedrive`, `exporting-data-from-pipedrive`, `custom-fields-formula-fields`). Caught automatically via `support.pipedrive.com/en-sitemap.xml`.
2. **Free Loss-Leaders:** `Split Test Automation` (`805` HubSpot installs) is **`FREE ONLY`** (lead magnet for Seventh Sense's `$80–$450/mo` email AI). Caught automatically via HubSpot `getListingDetailsV3 → pricingPlans`.
3. **Multi-App Credit Bundles:** `Integration Glue` publishes **10** separate HubSpot workflow apps under one credit license (`2–4` reviews each). Caught automatically via vendor-count bundle detection (`vendor_app_count >= 4`).
4. **Pipedrive Workflow-Action SDK Gap:** Pipedrive Automations does **not** allow third-party custom action blocks (only REST API, OAuth, Webhooks, and App Panels). Caught automatically via `assess_pipedrive_sdk()`.
5. **Hidden Acronym Incumbents & Free-Anchored Zoho SMBs:** Zoho's `WES for Zoho CRM` (`65` PAID reviews) is now expanded via alias matching; Tab 2 explicitly separates **Paid-Proven WTP** broken incumbents from **Free-Anchored** broken incumbents (`Commission Management 1.95★`, `Checklist 2.81★`).

---

## 5. Technical Architecture, Codebase Map & Hard Invariants

### Directory & Module Map

```text
opportunity-engine/
├── HANDBOOK.md                  # THIS FILE — complete strategy, science & next-iteration playbook
├── README.md                    # Quickstart & Stage-1 methodology overview
├── requirements.txt             # FastAPI, httpx, scikit-learn, scipy, numpy, pytest, playwright
├── app/
│   ├── main.py                  # FastAPI server & all REST API endpoints (port 8000)
│   ├── config.py                # All platform thresholds & explicit assumptions
│   ├── models.py                # Core Listing & Niche dataclasses
│   ├── router.py                # URL router (atlassian, hubspot, wordpress, apify)
│   ├── pipeline.py              # End-to-end single-store analysis pipeline
│   ├── niches.py                # TF-IDF + ARPACK SVD-LSA + k-means clustering
│   ├── metrics.py               # Demand, momentum, buildability, contestability, lanes, gates
│   ├── cohorts.py               # Full-frame newcomer cohorts, O/E, temporal backtest, PAVA
│   ├── ev.py                    # 4,000-draw Monte Carlo EV + Weitzman Pandora's Box
│   ├── reviews.py               # 1–3★ review themes, decay, workarounds, structural gaps
│   ├── buyer_intent.py          # Stage-2 live query audit, Free-Info Trap, pain threads, 3 wedges
│   ├── launch_optimizer.py      # Launch Auditor, Judo/R0 moats, Activation, Reverse-SaaS & Partner Kit
│   ├── portfolio.py             # Factor 4 Persona Mini-Suite Sequencer (Beachhead -> Paid)
│   ├── allocator.py             # 3,000-draw Beta-Bernoulli Thompson Sampling sprint allocator
│   ├── arbitrage.py             # v9–v10.1 Zero-Mirage Cross-CRM Arbitrage & Wounded Incumbents engine
│   ├── calibration.py           # Pre-registered tests, Bayesian updating, Brier, EVSI/Power, Blend
│   ├── store.py                 # SQLite persistence (runs, tests, forecasts, blind scores, caches)
│   ├── validate.py              # Accuracy battery (T1, T2, T4, T5, T6)
│   ├── timetravel.py            # T3/T3b WordPress Wayback time-machine validator
│   ├── clock.py                 # Freezable clock for deterministic historical runs
│   ├── cli.py                   # Headless CLI runner
│   └── adapters/
│       ├── hubspot.py           # HubSpot public RPC (~2,777 apps + getListingDetailsV3 dates)
│       ├── zoho_pipedrive.py    # Zoho CRM (1,255), Pipedrive (546), Pipedrive KB (567), Zoho Comm/KB, HubSpot pricingPlans
│       ├── atlassian.py         # Atlassian Cloud Marketplace (~7,871 apps + pricing + reviews)
│       ├── wordpress.py         # WordPress.org directory (~80,853 plugins)
│       └── apify.py             # Apify Store (~122k actors)
├── static/
│   ├── index.html               # Single-page editorial UI (high-odds B2B hero + modals)
│   ├── app.js                   # Frontend logic (Scanner, Suites, Deep Dive, Launch Audit, Allocator, 2-Tab Arbitrage)
│   └── styles.css               # Warm Swiss-editorial CSS design system
├── tests/
│   └── test_core.py             # 81 unit, regression & FastAPI integration tests
└── data/                        # Git-ignored local SQLite DB & 7-day/30-day .json.gz caches
```

### Key API Endpoints (`app/main.py`)

- `POST /api/analyze` & `GET /api/jobs/{id}` — Full single-store scan (HubSpot, Atlassian, WordPress, Apify)
- `GET /api/arbitrage?target=both&show_mirages=false&show_free_bundles=false&refresh=false` — **v10.1 Zero-Mirage Paid Cross-CRM Arbitrage + Local Wounded Incumbents + Zoho Paid Velocity**
- `GET /api/arbitrage/verify?query=...&store=zoho` — Live zero-auth **Zoho Official KB + Zoho Community Pain Threads + Pipedrive KB** check
- `GET /api/runs/{id}/suites` — Factor 4 Persona Mini-Suites
- `GET /api/launch-recs` & `POST /api/launch-audit` — Launch & Cold-Start Auditor + Reverse-SaaS / Partner Kit
- `GET /api/allocator` & `POST /api/allocator` — Thompson Sampling Exploit-vs-Explore Sprint Allocator
- `GET /api/tests`, `POST /api/tests`, `POST /api/tests/{id}/result` — Hash-locked 14-day scientific validation tests
- `POST /api/deepdive` & `POST /api/query-audit` — Stage-2 live buyer-intent & supply gate
- `GET /api/validation` — T1–T6 accuracy battery

### Exact Commands (Setup, Run, Test)

```bash
# 1. Setup virtual environment
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# 2. Run full test suite (81 tests must pass!)
.venv/bin/pytest -q

# 3. Verify Locked Test #1 integrity (when local data/engine.db exists)
.venv/bin/python -c "from app import store; t=store.get_test(3); print(t and t['intact'])"

# 4. Run live web server (port 8000)
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### 6 Hard Invariants (Next Iteration MUST NEVER Violate!)

1. **ENGINE FREEZE RULE:** Opportunity Engine is **feature-complete at `v10.1`**. Do **NOT** build `v11`, `v12`, or add new marketplaces unless real customer feedback from a live product sprint exposes a concrete gap. Tool-building is now a distraction from revenue!
2. **Stage-1 Frozen Baseline:** Never leak Stage-2 live web/arbitrage signals into `ev.py`, `metrics.py`, `niches.py`, or `timetravel.py` — historical backtests (`T1–T6`) must remain 100% leak-free.
3. **Locked Test Integrity:** Never alter existing rows in `tests` table; `card_hash` guarantees pre-registered test integrity.
4. **Zero Fabricated Data:** Zoho CRM and Pipedrive do NOT publish raw install counts — **never** fabricate or extrapolate fake installs for them.
5. **Zero Bot / CAPTCHA Bypassing:** Never bypass Cloudflare/403 walls (Zendesk, Reddit) — use only clean, sanctioned public APIs and sitemaps.
6. **Keep `data/` Out of Git:** `.gitignore` excludes `data/`, `.venv/`, and caches so the repo stays lean and credential-free.

---

## 6. Immediate Next-Iteration Playbook (Start Here Tomorrow!)

**Do NOT re-scan or re-debate the radar.** Start directly from our **Top 3 Verified Paid, Zero-Mirage, SDK-Feasible Winners (`v10.1`)**:

### The Verified Shortlist Ready to Build

| Priority | Product Concept | Verified HubSpot Dollar Proof | Target Store Opening | Why It Wins |
|---:|---|---|---|---|
| **#1 (Champion)** | **Read-Only Zoho CRM & Pipedrive Workflow Mapper + White-Label Agency Audit** (*"Howly for Zoho CRM"*) | **`$99–$399/mo`** (`Howly`: 247 inst, 27× `5.0★` solo indie; `Portal Audit`: 299 inst; `JetStack AI`: **`$1,250/mo`**, 189 inst = **735 companies**) | **Zoho CRM:** only `0–1` rev options (Zenatta just listed an unrated paid Health Check — proves agencies want it!). **Pipedrive:** **`0` rivals!** | **100% Read-Only REST API** (zero data-corruption fear, zero SDK limits), **Agency 10× buyer** (Zoho Partners already advertise *"Free Zoho CRM Audit"* & burn 8h manually), **only 15–20 agencies at `$149/mo` = `$3k/mo` MRR**, **India payouts**! |
| **#2 (Runner-up)** | **Live Two-Way Excel / Google Sheets Sync for Zoho CRM & Pipedrive** | **`$119–$499/mo`** (`Excel Integration` 364 inst + `Sheet Director` `$29–$199/mo` 270 inst) | **Zoho CRM:** only paid `Excel Add-In` sits at **`3.67★` (6 rev)**. **Pipedrive:** **`0` native Excel syncs!** | High recurring willingness-to-pay (`$100+/mo`), daily RevOps reporting workflow, 3-CRM REST portable. |
| **#3 (Runner-up)** | **Bulk Scheduled Deduplication Engine for Zoho CRM** | **`$10–$1,000/mo`** (`Koalify` 4,966 inst + `Dedupely` 3,842 inst = **8,808 companies**, 362 rev!) | **Zoho CRM:** `Dedupely`, `Koalify`, and `Insycle` are **ALL MISSING** from Zoho CRM! | Massive proven B2B budget (`$40–$540/mo`), continuous weekly hygiene schedule (low churn), Agency 10×. |

### Exact 14-Day Cash-First Sprint Protocol for Champion #1 (*"Howly for Zoho CRM"*)

1. **Day 1 (2 hours) — Free Zoho Developer Sandbox API Check + Lock Test Card:**
   - Sign up for a free Zoho CRM Developer Edition sandbox (`₹0`).
   - Verify exact live JSON fields returned by Zoho CRM v8 read-only endpoints:
     - `GET /crm/v8/settings/automation/workflow_rules` & `/workflow_rules/{id}`
     - `GET /crm/v8/settings/modules` & `/settings/fields?module=...`
     - `GET /crm/v8/settings/layouts`, `/settings/roles`, `/settings/profiles`
   - Lock a preregistered **14-day Test Card** in Opportunity Engine (`My tests`):
     - **Metric:** Real Zoho Partner portal audits run & paid founding-agency pre-orders out of **30 targeted Zoho Partner DMs/emails**.
     - **Pass mark:** `≥ 3` real partner portal audits run AND `≥ 1` paid pre-order (`$149/mo` or `$500` annual founder pass).
     - **Kill rule:** `< 3` real portal audits after 30 personalized outreach messages → **KILL immediately** and pivot to #2 or #3.
2. **Days 2–3 (48-Hour AI MVP in a clean new repo `/home/antigravity/zoho-portal-audit`):**
   - Read-only OAuth Zoho CRM connector + **1-click Sample Messy Portal Demo Mode** (zero-login instant "Aha!" moment!).
   - Visual **Workflow Dependency Graph** (detects conflicting field updates, inactive/orphaned rules, unused custom fields, webhook/function bottlenecks, permission gaps).
   - **0–100 Portal Health Score** + **1-Click White-Label Agency PDF Audit Report** (drop in partner logo → ready to hand to their `$5k` prospect!).
3. **Days 4–10 — Direct Agency Outreach (₹0 Ad Spend, No Waiting for Marketplace SEO):**
   - Pull **30 boutique Zoho Implementation Partners** (US/UK/AU/EU/India) from `https://www.zoho.com/partners/find-partner.html` whose websites already advertise *"Free Zoho CRM Audit"*.
   - Offer a **free 60-second white-label audit of 1 messy client portal** (no sales call required!) → convert impressed partners to **`$49/mo` Solo Consultant** (3 portals), **`$149/mo` Agency** (unlimited white-label PDFs + weekly broken-workflow drift alerts), or **`$500` Founding Agency Annual Pass** for Day-1 cash flow.
4. **Day 14 — Hard Kill or Scale:**
   - **PASS:** Publish on **Zoho Marketplace** (India INR/GST payouts!) → port the exact same read-only audit core to **Pipedrive** (`0` rivals!) within 48 hours → use Opportunity Engine's **Launch Auditor** & **Thompson Sampling Allocator** to manage growth!
   - **KILL:** Record failure cause (`Market`, `Wedge`, or `Distribution`) in `My tests` and immediately start the 14-day sprint for **#2 (Live Excel Sync)** or **#3 (Bulk Zoho Deduplication)**.
