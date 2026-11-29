"""Every tunable threshold and economic assumption lives here.

Rule: anything in this file is an ASSUMPTION, not a measurement. The UI surfaces
these values next to results so nobody mistakes them for data. They are the
parameters the calibration loop (backtests + logged outcomes) should refit.
"""

# --------------------------------------------------------------------------
# Ingestion
# --------------------------------------------------------------------------
DEFAULT_MAX_LISTINGS = {"wordpress": 2000, "apify": 4000}
HARD_MAX_LISTINGS = 10000

# --------------------------------------------------------------------------
# Listing classification ("quality supply" definition)
# --------------------------------------------------------------------------
QUALITY = {
    "wordpress": {"min_rating": 4.3, "min_ratings": 10, "max_days_since_update": 180},
    "apify": {"min_rating": 4.3, "min_ratings": 3},
}
ABANDONED_DAYS = 365          # wordpress: no update in 12 months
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
}
PLATFORM_RISK_PENALTY = {"LOW": 1.0, "MEDIUM": 0.8, "HIGH": 0.6}

# --------------------------------------------------------------------------
# Economic assumptions, expressed as (P10, P50, P90). Sampled log-normally.
# "shared" params are platform-wide unknowns: drawn once per simulation and
# applied to every niche, so they widen EV ranges but don't fake rank noise.
# --------------------------------------------------------------------------
ECONOMICS = {
    "wordpress": {
        "unit": "active installs",
        "shared": {
            "paid_conversion": (0.005, 0.015, 0.04),   # freemium -> paid
            "arpu_year_usd": (30, 70, 150),
        },
        "niche": {
            "month12_ramp": (0.08, 0.25, 0.6),        # fraction of capturable reached by month 12
        },
    },
    "apify": {
        "unit": "monthly users",
        "shared": {
            "net_rev_per_user_month_usd": (0.5, 3.0, 10.0),  # after Apify's 20% cut
        },
        "niche": {
            "month12_ramp": (0.1, 0.3, 0.7),
        },
    },
}
# Entrant capture of displaceable demand: base = 1 / (effective competitors + 2)
ENTRANT_CAPTURE_SPREAD = (0.4, 1.0, 2.0)  # multiplicative P10/P50/P90 around the base
DEMAND_MEASUREMENT_SPREAD = {"wordpress": (0.95, 1.1, 1.3), "apify": (0.9, 1.0, 1.1)}
MOMENTUM_NOISE_SPREAD = (0.85, 1.0, 1.15)
SIMULATIONS = 4000
RANK_BY_PERCENTILE = 25       # conservative ranking: P25 of month-12 MRR
TOP_K_STABILITY = 3

# --------------------------------------------------------------------------
# Validation tests (pre-registered kill criteria)
# --------------------------------------------------------------------------
KILL_SWITCH = {
    "wordpress": ("Landing page + waitlist targeting the #1 complaint; drive ~300 visitors from "
                  "the niche's search terms and the incumbents' support forums.",
                  "Kill if < 5% waitlist conversion or < 3 pre-orders in 14 days."),
    "apify": ("Publish an MVP Actor fixing the #1 gap (Apify has no review queue).",
              "Kill if < 20 unique users or < 3 repeat users in 14 days."),
}

# Optional LLM (only used for reading reviews + writing prose, never for scores)
LLM_MODEL = "gemini-2.5-flash"
