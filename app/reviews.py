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
    corpus = "\n".join(f"- ({r['rating']}★, {r['plugin']}) {r['title']}: {r['body'][:400]}" for r in neg[:60])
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
    neg = [r for r in allr if r["rating"] <= 3]
    out = {"reviews_read": len(allr), "negative_reviews": len(neg),
           "sources": list(reviews_by_listing.keys()), "themes": _themes(neg), "llm_needs": _llm(niche, neg),
           "method": "lexicon" + ("+llm" if os.environ.get("GEMINI_API_KEY") else "")}
    niche.unmet_needs = out
    return out


def structural_gaps(niche: Niche, platform: str) -> list[str]:
    """Gap evidence derivable without review text (used for every platform)."""
    m, sc = niche.metrics, niche.metrics["status_counts"]
    g = []
    if sc["abandoned"] and m["abandoned_share"] >= 0.01:
        g.append(f"{sc['abandoned']} abandoned/under-maintenance listing(s) holding "
                 f"{m['abandoned_share']:.0%} of demand")
    if sc["weak"]:
        why = f"rated < {config.WEAK_RATING}★ or legacy Connect EOL" if platform == "atlassian" else f"rated < {config.WEAK_RATING}★"
        g.append(f"{sc['weak']} weak incumbent(s) ({why})")
    if sc["unproven"] and sc["unproven"] >= m["listings"] / 2:
        g.append(f"{sc['unproven']}/{m['listings']} listings have too few reviews to prove quality")
    if m.get("unresolved_support_share") and m["unresolved_support_share"] >= 0.3:
        g.append(f"{m['unresolved_support_share']:.0%} of recent support threads unresolved")
    if m.get("negative_review_share") and m["negative_review_share"] >= 0.12:
        g.append(f"{m['negative_review_share']:.0%} of all ratings are 1–2★")
    if m["quality_count"] == 0:
        g.append("No listing meets the quality bar")
    if m.get("new_entrant_share", 0) >= 0.2:
        g.append(f"New entrants already hold {m['new_entrant_share']:.0%} of demand (niche is open)")
    return g
