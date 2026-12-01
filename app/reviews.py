"""Unmet-need mining from incumbents' negative reviews.

Default path is deterministic (complaint lexicon + counts + verbatim quotes).
If GEMINI_API_KEY is set, an LLM additionally groups the same reviews into
specific jobs-to-be-done. The LLM only reads text; it never produces scores.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter

import httpx

from . import config
from .models import Niche

THEMES = {
    "Breaks / bugs / conflicts": ["broke", "broken", "bug", "error", "crash", "conflict", "not working",
                                  "doesn't work", "does not work", "stopped working", "fatal", "white screen",
                                  "issue", "problem"],
    "Paywall / upsell / pricing": ["pro version", "premium", "upsell", "paid", "nag", "upgrade", "license",
                                   "subscription", "price", "expensive", "money", "refund", "freemium", "ads"],
    "Slow / bloated": ["slow", "bloat", "heavy", "performance", "speed", "load time"],
    "Poor support": ["no support", "support team", "support forum", "support is", "support was", "contacted support",
                     "no response", "ignored", "unanswered", "no reply", "never replied", "developer doesn"],
    "Hard to use / confusing": ["confusing", "complicated", "difficult", "hard to", "interface", "not intuitive",
                                "too many settings", "learning curve"],
    "Missing capability": ["missing", "doesn't have", "does not have", "no option", "lack", "wish",
                           "would be nice", "can't", "cannot", "unable"],
    "Compatibility / updates": ["php", "compatible", "compatibility", "after update", "latest version",
                                "woocommerce", "elementor", "theme", "multisite"],
    "Data loss / security / spam": ["lost", "deleted", "security", "hacked", "malware", "spam", "privacy", "gdpr"],
}


# Phase 4.2: External walls an indie builder cannot fix (outages, bans, rate-limits, install permissions)
_EXTERNAL_WALL_RE = re.compile(
    r"\b(502|503|504|outage|downtime|server down|rate[- ]limit|ip ban|account (banned|suspended)|"
    r"blocked by|captcha|cloudflare|failed to install|install(ation)? error|marketplace billing)\b",
    re.I,
)
_FIXABLE_WORDS = [w for k in ("Paywall / upsell / pricing", "Slow / bloated", "Hard to use / confusing", "Missing capability") for w in THEMES[k]]

# Phase 4.3: Strict verified workaround patterns (high precision — 0 matches honestly beats false positives)
_WORKAROUND_RE = re.compile(
    r"\b(workaround|work around|switched to|moving to|moved to|migrated to|"
    r"export(ing)? to (excel|csv|sheets|spreadsheets)|manual(ly)? (copy|export|track|update|spreadsheet)|"
    r"had to (write|build|use|create) (a |our own )?(script|workaround|spreadsheet|macro)|"
    r"custom script|functions\.php|zapier|make\.com|cron job|built our own|"
    r"hacked together|using (excel|google sheets|google spreadsheets|spreadsheets) instead)\b",
    re.I,
)


def _is_external_wall(txt: str) -> bool:
    return bool(_EXTERNAL_WALL_RE.search(txt)) and not any(w in txt for w in _FIXABLE_WORDS)


def _workarounds(neg: list[dict]) -> dict:
    quotes: list[str] = []
    count = 0
    for r in neg:
        txt = f"{r['title']}. {r['body']}"
        if _WORKAROUND_RE.search(txt):
            count += 1
            if len(quotes) < 3:
                q = re.sub(r"\s+", " ", f"{r['title']} — {r['body']}").strip()
                quotes.append(q[:240] + ("…" if len(q) > 240 else ""))
    return {"count": count, "quotes": quotes}


def _themes(neg: list[dict]) -> list[dict]:
    counts: Counter = Counter()
    quotes: dict[str, list[str]] = {}
    for r in neg:
        txt = f"{r['title']}. {r['body']}".lower()
        for theme, words in THEMES.items():
            if any(w in txt for w in words):
                counts[theme] += 1
                if len(quotes.setdefault(theme, [])) < 2:
                    q = re.sub(r"\s+", " ", f"{r['title']} — {r['body']}").strip()
                    quotes[theme].append(q[:220] + ("…" if len(q) > 220 else ""))
    n = len(neg) or 1
    return [{"theme": t, "share": c / n, "count": c, "quotes": quotes.get(t, [])}
            for t, c in counts.most_common(4)]


def _llm(niche: Niche, neg: list[dict]) -> list[dict] | None:
    key = os.environ.get("GEMINI_API_KEY")
    if not key or len(neg) < 5:
        return None
    corpus = "\n".join(f"- ({r['rating']}★, {r.get('plugin', '')}) {r['title']}: {r['body'][:400]}" for r in neg[:60])
    prompt = (f"These are recent 1-3 star reviews of the leading products in the niche '{niche.label}'.\n"
              "Group them into at most 4 specific, buildable unmet needs (jobs-to-be-done a new product "
              "could solve better). For each give: need (<=12 words), share (fraction of reviews), and one "
              "verbatim quote. Only use evidence in the reviews. Respond as JSON list of objects with keys "
              f"need, share, quote.\n\nReviews:\n{corpus}")
    try:
        r = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{config.LLM_MODEL}:generateContent",
            params={"key": key}, timeout=60,
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}})
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(text)
        return [d for d in data if isinstance(d, dict) and "need" in d][:4]
    except Exception:
        return None


def mine(niche: Niche, reviews_by_listing: dict[str, list[dict]]) -> dict:
    allr = [r for rs in reviews_by_listing.values() for r in rs]
    neg_all = [r for r in allr if r["rating"] <= 3]
    neg_text = [r for r in neg_all if r.get("has_text", True) and len(r.get("body") or "") >= 10]
    neg = [r for r in neg_text if not _is_external_wall(f"{r['title']}. {r['body']}".lower())]
    filtered = len(neg_text) - len(neg)
    # Rules 12 & 14: 1-2* share, rating spread, and incumbent response rate to negative reviews
    ratings = [float(r["rating"]) for r in allr if r.get("rating") is not None]
    low_share = (sum(1 for x in ratings if x <= 2.0) / len(ratings)) if len(ratings) >= 5 else None
    if len(ratings) >= 5:
        mu = sum(ratings) / len(ratings)
        spread = (sum((x - mu) ** 2 for x in ratings) / len(ratings)) ** 0.5
    else:
        spread = None
    resp_neg = [r for r in neg_all if "responded" in r]
    v_resp = (sum(1 for r in resp_neg if r["responded"]) / len(resp_neg)) if len(resp_neg) >= 5 else None
    out = {"reviews_read": len(allr), "negative_reviews": len(neg),
           "external_walls_filtered": filtered,
           "low_star_share": round(low_share, 3) if low_share is not None else None,
           "rating_spread": round(spread, 2) if spread is not None else None,
           "vendor_response_rate": round(v_resp, 3) if v_resp is not None else None,
           "sources": list(reviews_by_listing.keys()),
           "workarounds": _workarounds(neg),
           "themes": _themes(neg), "llm_needs": _llm(niche, neg),
           "method": "lexicon" + ("+llm" if os.environ.get("GEMINI_API_KEY") else "")}
    niche.unmet_needs = out
    return out


def structural_gaps(niche: Niche, platform: str) -> list[str]:
    """Gap evidence derivable without review text (used for every platform)."""
    m, sc = niche.metrics, niche.metrics["status_counts"]
    un = niche.unmet_needs or {}
    g = []
    if sc["abandoned"] and m["abandoned_share"] >= 0.01:
        sw = f" (switching cost: {m['switching_cost']} — est.)" if m.get("switching_cost") else ""
        g.append(f"{sc['abandoned']} abandoned/under-maintenance listing(s) holding "
                 f"{m['abandoned_share']:.0%} of demand{sw}")
    if sc["weak"]:
        why = f"rated < {config.WEAK_RATING}★ or legacy Connect EOL" if platform == "atlassian" else f"rated < {config.WEAK_RATING}★"
        g.append(f"{sc['weak']} weak incumbent(s) ({why})")
    if sc["unproven"] and sc["unproven"] >= m["listings"] / 2:
        g.append(f"{sc['unproven']}/{m['listings']} listings have too few reviews to prove quality")
    if m.get("unresolved_support_share") and m["unresolved_support_share"] >= 0.3:
        g.append(f"{m['unresolved_support_share']:.0%} of recent support threads unresolved")
    if un.get("vendor_response_rate") is not None and un["vendor_response_rate"] < 0.25:
        g.append(f"Inattentive incumbents: leaders replied to only {un['vendor_response_rate']:.0%} of recent negative reviews")
    if m.get("negative_review_share") and m["negative_review_share"] >= 0.12:
        g.append(f"{m['negative_review_share']:.0%} of all ratings are 1–2★")
    elif un.get("low_star_share") and un["low_star_share"] >= 0.20:
        g.append(f"{un['low_star_share']:.0%} of recent reviews are 1–2★ (rating spread {un.get('rating_spread') or 0:.2f}★)")
    if m["quality_count"] == 0:
        g.append("No listing meets the quality bar")
    if m.get("new_entrant_share", 0) >= 0.2:
        g.append(f"New entrants already hold {m['new_entrant_share']:.0%} of demand (niche is open)")
    return g
