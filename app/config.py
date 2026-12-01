"""Every tunable threshold and economic assumption lives here.

Rule: anything in this file is an ASSUMPTION, not a measurement. The UI surfaces
these values next to results so nobody mistakes them for data. They are the
parameters the calibration loop (backtests + logged outcomes) should refit.
"""

# --------------------------------------------------------------------------
# Ingestion
# --------------------------------------------------------------------------
DEFAULT_MAX_LISTINGS = {"wordpress": 2000, "apify": 4000, "atlassian": 2000, "hubspot": 2800}
HARD_MAX_LISTINGS = 10000

# --------------------------------------------------------------------------
# Listing classification ("quality supply" definition)
# --------------------------------------------------------------------------
QUALITY = {
    "wordpress": {"min_rating": 4.3, "min_ratings": 10, "max_days_since_update": 180},
    "apify": {"min_rating": 4.3, "min_ratings": 3},
    "atlassian": {"min_rating": 4.2, "min_ratings": 5, "max_days_since_update": 365},
    "hubspot": {"min_rating": 4.2, "min_ratings": 5, "max_days_since_update": 365},
}
ABANDONED_DAYS = 365          # no update in 12 months
WEAK_RATING = 3.8             # rated, enough reviews, but below this = weak incumbent

# How much of a listing's demand counts as "displaceable" by a better entrant
DISPLACEABLE_WEIGHT = {"quality": 0.0, "mixed": 0.5, "unproven": 0.4, "weak": 1.0, "abandoned": 1.0}

# --------------------------------------------------------------------------
# Niche clustering
# --------------------------------------------------------------------------
LISTINGS_PER_NICHE = 20       # target average cluster size -> k = n / this
MIN_NICHES, MAX_NICHES = 8, 200
LOOSE_COHESION_RATIO = 0.8    # flag niches with cohesion < this x median cohesion

# --------------------------------------------------------------------------
# Gates (pass/fail). A single failure removes the niche from the ranking.
# --------------------------------------------------------------------------
GATES = {
    "wordpress": {"min_listings": 3, "min_demand": 20_000, "min_momentum": 0.80,
                  "saturated_underserved_share": 0.10, "saturated_min_quality": 2},
    "apify": {"min_listings": 3, "min_demand": 300, "min_momentum": 0.80,
              "saturated_underserved_share": 0.10, "saturated_min_quality": 2},
    "atlassian": {"min_listings": 3, "min_demand": 200, "min_momentum": 0.80,
                  "saturated_underserved_share": 0.10, "saturated_min_quality": 2},
    "hubspot": {"min_listings": 3, "min_demand": 200, "min_momentum": 0.80,
                "saturated_underserved_share": 0.10, "saturated_min_quality": 2},
}
STRICT_PLATFORM_RISK_GATE = False  # if True, HIGH platform risk is a gate, not a penalty

# --------------------------------------------------------------------------
# Platform-dependency risk. Keyword -> level, matched against niche text.
# Penalty multiplies durability (and therefore EV).
# --------------------------------------------------------------------------
PLATFORM_RISK_KEYWORDS = {
    "wordpress": {
        # Features WordPress core has absorbed or is actively absorbing.
        "HIGH": ["sitemap", "lazy load", "lazyload", "classic editor", "classic widgets",
                 "application password", "disable gutenberg"],
        "MEDIUM": ["block editor", "gutenberg", "two factor", "2fa", "performance lab", "webp"],
    },
    "apify": {
        # Target-site anti-scraping / legal risk.
        "HIGH": ["linkedin"],
        "MEDIUM": ["instagram", "facebook", "tiktok", "amazon", "twitter", "x.com",
                   "google maps", "google search", "youtube", "threads"],
    },
    "atlassian": {
        # Areas Atlassian is absorbing natively (Rovo AI, native Jira Automation).
        "HIGH": ["rovo", "atlassian intelligence", "jira automation"],
        "MEDIUM": ["ai agent", "virtual agent", "whiteboard", "compass"],
    },
    "hubspot": {
        # Areas HubSpot is absorbing natively (Breeze AI, native Data Sync, native Payments).
        "HIGH": ["breeze", "hubspot payments", "data sync by hubspot"],
        "MEDIUM": ["ai agent", "copilot", "enrichment", "chatspot"],
    },
}
PLATFORM_RISK_PENALTY = {"LOW": 1.0, "MEDIUM": 0.8, "HIGH": 0.6}

# --------------------------------------------------------------------------
# Builder profile: solo, no capital, software built by an AI developer.
# Niches matching these are gated (not penalized): they need money, partners,
# or licenses that this operator doesn't have.
# --------------------------------------------------------------------------
BUILDER_BLOCKERS = {
    "wordpress": ["payment gateway", "gateway", "credit card", "pci", "bank", "banking", "hipaa",
                  "kyc", "insurance", "lottery", "casino"],
    "apify": ["kyc", "hipaa", "casino", "lottery"],
    "atlassian": ["hipaa", "fedramp", "soc 2", "iso 27001", "sap erp", "banking"],
    "hubspot": ["hipaa", "fedramp", "soc 2", "banking", "erp", "telephony carrier"],
}
GATE_FIRST_PARTY_LEADER_SHARE = 0.5   # first-party/official leader holding >= this share -> gate

# --------------------------------------------------------------------------
# Entrant base rates (the core of the EV). MEASURED, per niche.
# --------------------------------------------------------------------------
TRACTION = {"wordpress": 1_000, "apify": 100, "atlassian": 100, "hubspot": 100}   # active installs / monthly users / company installs
RECENT_AGE_BUCKETS = [(90, 180), (180, 365), (365, 730)]   # "recent entrant": added 3-24 months ago
OLD_AGE_BUCKETS = [(730, 1095), (1095, 1460)]               # older cohort used to predict the recent one
ENTRANT_WINDOW_DAYS = (RECENT_AGE_BUCKETS[0][0], RECENT_AGE_BUCKETS[-1][1])
# Gamma(k, k) prior on a niche's O/E multiplier, k in units of expected successes.
# k is picked by the temporal backtest; if niche history shows no skill, use a strong prior.
PRIOR_GRID = [0.5, 1, 2, 4, 8, 16, 32, 64]
NO_SKILL_PRIOR = 64
# Backtest honesty (Bailey & López de Prado): k is chosen on one half of the niches and
# scored on the other (2-fold, swapped), and skill gets a niche-level bootstrap CI.
# Niche odds are trusted only if the CI's lower bound is above zero.
BACKTEST_BOOTSTRAP = 1000
BACKTEST_CI = (5, 95)
# Newcomer odds: entrants by the platform owner, or by an author who already had a listing
# with >= BACKED_DEMAND before launching, are excluded (they launch into an existing user base).
PLATFORM_OWNERS = {"wordpress": {"wordpress.org", "automattic", "woocommerce", "wordpress performance team"},
                   "apify": {"apify"},
                   "atlassian": {"atlassian", "atlassian labs"},
                   "hubspot": {"hubspot", "hubspot, inc.", "hubspot labs"}}
BACKED_DEMAND = {"wordpress": 10_000, "apify": 1_000, "atlassian": 1_000, "hubspot": 1_000}
MIN_OWN_WINNERS_FOR_PAYOFF = 3                  # else payoff falls back to platform-wide winners
# Closed = enough entrants that an average niche would have produced >= 3 successes
# (P(0 | Poisson 3) ~ 5%), yet none did.
CLOSED_NICHE = {"min_expected": 3.0, "max_successes": 0}
UNTESTED_MAX_ENTRANTS = 5                       # fewer recent entrants than this = untested
COHORT_DETAIL_SAMPLE = {"apify": 150, "atlassian": 60, "hubspot": 50}  # detail/version lookups per niche
ACTOR_META_TTL_DAYS = 7

# --------------------------------------------------------------------------
# Platform-owner entry hazard (Wen & Zhu 2019, SMJ; Zhu & Liu 2018, SMJ): owners enter the
# popular complement niches, and incumbents there lose share. MEASURED part: did the owner
# launch a listing in this niche within OWNER_RECENT_DAYS? CURATED part: published owner
# roadmap terms. The durability hit is an ASSUMPTION (P10, P50, P90), capped at 1.
# --------------------------------------------------------------------------
OWNER_RECENT_DAYS = 730
OWNER_ROADMAP_TERMS = {
    "wordpress": ["mcp", "abilities api", "ai client", "ai provider", "ai experiments"],
    "apify": ["mcp server", "rag web browser", "website content crawler"],
    "atlassian": ["rovo", "atlassian intelligence", "jira product discovery", "compass"],
    "hubspot": ["breeze", "breeze intelligence", "hubspot data sync", "commerce hub"],
}
OWNER_HAZARD_DURABILITY = (0.5, 0.75, 1.0)

# --------------------------------------------------------------------------
# Regime breaks: platform rule changes that make HISTORICAL entrant odds overstate today's.
# Apify, 2026-11-19: in crowded areas, low-usage new Actors are no longer shown in Store
# search or category pages (blog.apify.com/apify-store-search-update). The categories below
# map Apify's published list of crowded areas onto Store category IDs.
# A niche is "crowded" if >= REGIME_MIN_SHARE of its listings carry one of these tags.
# Operator decision: such niches are GATED (a solo newcomer can't buy distribution there).
# --------------------------------------------------------------------------
APIFY_CROWDED_2026 = {
    # social media
    "INSTAGRAM", "TIKTOK", "FACEBOOK", "YOUTUBE", "LINKEDIN", "X_TWITTER",
    # Google
    "GOOGLE", "GOOGLE_MAPS",
    # online stores and marketplaces
    "SHOPIFY", "CLASSIFIEDS_AND_PEER_TO_PEER", "SCRAPE_CLASSIFIEDS_AND_P2P_MARKETPLACE_LISTINGS",
    "EXTRACT_VEHICLE_LISTINGS_AND_AUTOMOTIVE_DATA", "AUTOMOTIVE",
    # apps and code
    "APPLE_APP_STORE", "RESEARCH_APP_STORES_AND_SOFTWARE_MARKETS", "GITHUB",
    # business data
    "GET_COMPANY_REGISTRIES_AND_FILINGS", "CHECK_COMPLIANCE_AND_ESG", "YELLOW_PAGES",
    # news, finance, monitoring
    "NEWS_ARTICLES", "NEWS_AND_ARTICLES", "COLLECT_NEWS_AND_ARTICLES",
    "TRACK_FINANCIAL_MARKETS_AND_TRADING_DATA", "MONITOR_AND_ALERT_ON_WEBSITE_CHANGES",
}
REGIME_BREAKS = {
    "apify": {"since": "2026-11-19", "categories": APIFY_CROWDED_2026, "gate": True,
              "note": "Apify Store search now hides low-usage new Actors in crowded areas"},
}
REGIME_MIN_SHARE = 0.5

# --------------------------------------------------------------------------
# Monetization assumptions, expressed as (P10, P50, P90). Sampled log-normally.
# These are platform-wide unknowns: drawn once per simulation and applied to
# every niche, so they widen EV ranges but don't fake rank noise.
# --------------------------------------------------------------------------
ECONOMICS = {
    "wordpress": {
        "unit": "active installs",
        "shared": {
            "paid_conversion": (0.005, 0.015, 0.04),   # freemium -> paid
            "arpu_year_usd": (30, 70, 150),
        },
    },
    "apify": {
        "unit": "monthly users",
        "shared": {
            "net_rev_per_user_month_usd": (0.5, 3.0, 10.0),  # after Apify's 20% cut
        },
    },
    "atlassian": {
        "unit": "company installs",
        "shared": {
            # Fraction of active company installs above Atlassian's free <=10-user tier (ASSUMPTION).
            # Monthly price per paying 25-seat team is MEASURED per niche from /pricing/cloud/live!
            # 0% Atlassian revenue share up to $1M lifetime on Runs on Atlassian Forge apps.
            "paid_site_share": (0.20, 0.35, 0.55),
            "fallback_price_month_usd": (25.0, 50.0, 120.0),
        },
    },
    "hubspot": {
        "unit": "company installs",
        "shared": {
            # HubSpot does not take rev share on external MoR billing (use Paddle / Dodo Payments / LemonSqueezy ~5%).
            "paid_site_share": (0.15, 0.30, 0.50),
            "fallback_price_month_usd": (29.0, 59.0, 149.0),
        },
    },
}
DEMAND_MEASUREMENT_SPREAD = {"wordpress": (0.95, 1.1, 1.3), "apify": (0.9, 1.0, 1.1),
                             "atlassian": (0.95, 1.0, 1.05), "hubspot": (0.95, 1.0, 1.05)}
MOMENTUM_NOISE_SPREAD = (0.85, 1.0, 1.15)
MOMENTUM_ELASTICITY = 0.5     # payoff x momentum^this (winners' demand already reflects the past)
SIMULATIONS = 4000
RANK_BY_PERCENTILE = 25       # conservative ranking: P25 of expected MRR
TOP_K_STABILITY = 3

# --------------------------------------------------------------------------
# Validation tests (pre-registered kill criteria)
# --------------------------------------------------------------------------
KILL_SWITCH = {   # ZERO CASH + BEHAVIORAL (Rule 6: count real installs/usage, not waitlists alone)
    "wordpress": ("Ship a minimal free MVP plugin (1–2 days with AI) targeting the #1 complaint on wordpress.org "
                  "or via a direct GitHub download + live demo; share only in free channels (incumbent support "
                  "forums, Reddit/communities). No ads.",
                  "Kill if < 15 real installs or < 3 active repeat users within 14 days of launch."),
    "apify": ("Publish an MVP Actor fixing the #1 gap from a free Apify account (Apify has no review queue); "
              "announce it only in free places (Apify Discord/forum, Reddit, GitHub README).",
              "Kill if < 20 unique users or < 3 repeat users in 14 days."),
    "atlassian": ("Build a 1–2 day free Runs-on-Atlassian Forge MVP ($0 hosting, works with Gmail/PAN) fixing the #1 "
                  "complaint; share a direct Forge install link + 2-min demo video in Atlassian Community and r/jira "
                  "or r/confluence while Marketplace review runs (10–15 business days). Flip to Paid after real teams use it.",
                  "Kill if < 5 real company installs / active trials in 14 days live (or < 15 free installs in 30 days)."),
    "hubspot": ("Build a 1–2 day OAuth HubSpot CRM Card / Workflow Action MVP (free starter tier; use Paddle/Dodo Payments "
                "for paid tier); pitch 10 RevOps agencies + post 30s GIF in HubSpot Community & r/hubspot.",
                "Kill if < 5 real company installs or < 1 paid/agency pilot within 14 days."),
}
# Scientific test loop (Camuffo et al. 2020 Mgmt Sci; 2024 SMJ: RCTs, 875 startups).
# Each test is a pre-registered card: theory -> hypothesis -> metric -> threshold -> deadline,
# locked when started. Pass/kill is decided by the pre-registered threshold, never by mood.
KILL_METRIC = {"wordpress": ("real installs or active trials in 14 days", 15),
               "apify": ("unique active users in 14 days", 20),
               "atlassian": ("real company installs or active trials in 14 days", 5),
               "hubspot": ("real company installs or agency pilots in 14 days", 5)}
TEST_DAYS = 14
# Bayes: how informative is a 14-day pass about eventual traction? ASSUMPTIONS until you have
# >= CALIBRATION_MIN_FOLLOWUPS tests with a 6-12-month traction follow-up; then they're refit
# from your own record (Beta(1,1) priors).
TEST_LIKELIHOOD = {"pass_if_success": 0.8, "pass_if_fail": 0.3}
CALIBRATION_MIN_FOLLOWUPS = 8
MAX_PIVOTS_SUGGESTED = 2      # RCT finding: 1-2 focused pivots beat 0 or many

# Optional LLM (only used for reading reviews + writing prose, never for scores)
LLM_MODEL = "gemini-2.5-flash"

# --------------------------------------------------------------------------
# v4: Validation, Pandora's-box search (Weitzman 1979), Exit value (Acquire.com)
# --------------------------------------------------------------------------
# Small SaaS median acquisition multiple: 3.9x annual profit in 2024 & 2025 (Acquire.com Jan 2026
# Multiples Report). ASSUMPTION for this specific user's future exit; margin ~85% solo software.
EXIT_PROFIT_MULTIPLE = (3.0, 3.9, 5.0)
EXIT_PROFIT_MARGIN = 0.85

# Weitzman (1979) Pandora's-box search: zero cash spent, so the cost of one 14-day test is purely
# the opportunity cost of one test slot = median niche E[MRR] * SLOT_COST_FACTOR (scaled relative to
# the landscape so wide-upside niches beat dull safe ones without requiring a dollar wage input).
PANDORA_SLOT_COST_FRAC = 1.0

# Time-travel test (T3): rebuild wordpress.org as of T0 from Internet Archive snapshots and score
# against real newcomer outcomes over [T0, T1).
TIMETRAVEL = {
    "t0": "2024-11-15",
    "t1": "2025-11-15",
    "fetch_top": 1200,       # ~60 niches (20 listings/niche), fast enough for a polite archive pass
    "momentum_top": 350,     # top-4 per niche need 6-month-earlier installs for momentum
    "momentum_days": 180,
}
WAYBACK_CONCURRENCY = 2

# Validation thresholds (T1-T5)
VALIDATION = {
    "synthetic_min_spearman": 0.60,
    "placebo_trials": 200,
    "placebo_max_fpr": 0.10,
    "stability_seeds": 5,
    "stability_min_jaccard": 0.60,
    "audit_sample": 30,
    "audit_min_match": 0.95,
}

# --------------------------------------------------------------------------
# v5.1: Empirical playbook hygiene, diagnostics, calibration bar & test contract
# --------------------------------------------------------------------------
MIN_INDEPENDENT_PUBLISHERS = 3       # Phase 1.3: >=3 distinct publishers to count as a real niche
MERGE_KEYWORD_OVERLAP = 0.67         # Szymkiewicz-Simpson overlap on label keywords (>=2/3 shared)
MERGE_CENTROID_COSINE = 0.65         # or TF-IDF centroid cosine >= this -> merge duplicate clusters
MONOPOLY_TOP3_SHARE = 0.85           # Phase 2.1: monopoly lock-in diagnostic flag
MONOPOLY_HHI = 0.55
MONOPOLY_MIN_LISTINGS = 6
CLONE_JACCARD = 0.60                 # Phase 2.4: cross-publisher title-token Jaccard >= this = look-alike
CLONE_DENSITY_FLAG = 0.55            # flag if >= 55% of listings are cross-publisher title look-alikes
HOST_ABSORPTION_TERMS = {            # Phase 2.8: host plugin/platform feature absorption risk (flag only)
    "wordpress": ["elementor", "woocommerce", "acf", "advanced custom fields", "gutenberg", "divi", "beaver builder"],
    "apify": ["browser", "playwright", "puppeteer", "crawlee"],
    "atlassian": ["rovo", "jira automation", "whiteboard", "whiteboards", "jira forms", "atlassian goals"],
    "hubspot": ["breeze", "hubspot data sync", "hubspot payments", "commerce hub"],
}
CALIBRATION_MIN_GAIN = 0.005         # Phase 3.5: Brier AND Log-Loss must beat naive by >= this to claim "Calibrated"
TEST_MIN_SAMPLE = {                  # Phase 5.3: pre-registered minimum sample -> below this = "inconclusive"
    "wordpress": ("targeted demo/download views", 150),
    "apify": ("store page views or community clicks", 50),
    "atlassian": ("targeted demo views or community replies", 50),
    "hubspot": ("targeted demo views or RevOps agency replies", 40),
}

# --------------------------------------------------------------------------
# v5.2: Selected QuantScope diagnostics (Rules 6, 26, 30, 31, 35)
# --------------------------------------------------------------------------
SWITCHING_COST_TERMS = {             # Rule 30 (ASSUMPTION/DIAGNOSTIC): sticky data/workflows vs plug-and-play
    "HIGH": ["migration", "backup", "restore", "crm", "erp", "test management", "repository", "database",
             "audit", "compliance", "sso", "saml", "ldap", "accounting", "lms", "membership", "ecommerce"],
    "LOW": ["gadget", "chart", "charts", "export", "exporter", "pdf", "csv", "poker", "estimation",
            "timer", "calculator", "scraper", "extractor", "crawler", "qrcode", "markdown", "table", "badge"],
}
GENERALIST_SUITE_TERMS = (           # Rules 26 & 31: all-in-one suites create room for sharp single-job specialists
    "all-in-one", "all in one", "suite", "ppm", "enterprise", "platform", "bundle", "complete", "ultimate",
)
INTENT_ONLY_WORDS = ("waitlist", "upvote", "upvotes", "survey", "likes", "interest")
