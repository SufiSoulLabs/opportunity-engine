"""Detect platform + scope from a user-entered URL."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, urlparse

SUPPORTED = {
    "wordpress": "wordpress.org/plugins (whole directory, /search/<term>/, /tags/<tag>/, /browse/<popular|new|...>/)",
    "apify": "apify.com/store (whole store, ?search=<term>, /categories/<category>)",
    "atlassian": "marketplace.atlassian.com (all Cloud apps, ?product=jira|confluence, ?query=<term>, /categories/<cat>)",
    "hubspot": "ecosystem.hubspot.com/marketplace/apps (all ~2,778 B2B apps, ?query=<term>, /categories/<cat>)",
}


class UnsupportedURL(ValueError):
    pass


@dataclass
class Target:
    platform: str
    mode: str            # "all" | "search" | "tag" | "browse" | "category" | "product"
    value: Optional[str]
    label: str


def route(url: str, focus: Optional[str] = None) -> Target:
    raw = url.strip()
    if not re.match(r"^https?://", raw):
        raw = "https://" + raw
    u = urlparse(raw)
    host = u.netloc.lower().removeprefix("www.")
    path = u.path.rstrip("/")
    qs = parse_qs(u.query)
    focus = (focus or "").strip() or None

    if host == "wordpress.org" and path.startswith("/plugins"):
        if focus:
            return Target("wordpress", "search", focus, f'wordpress.org plugins matching "{focus}"')
        m = re.match(r"^/plugins/(search|tags|browse)/([^/]+)", path)
        if m:
            kind, val = m.group(1), m.group(2).replace("+", " ")
            mode = {"search": "search", "tags": "tag", "browse": "browse"}[kind]
            return Target("wordpress", mode, val, f"wordpress.org plugins · {kind}: {val}")
        if "s" in qs:
            return Target("wordpress", "search", qs["s"][0], f'wordpress.org plugins matching "{qs["s"][0]}"')
        return Target("wordpress", "browse", "popular", "wordpress.org plugin directory (by popularity)")

    if host in ("apify.com", "console.apify.com") and (path.startswith("/store") or path == ""):
        if focus:
            return Target("apify", "search", focus, f'Apify Store actors matching "{focus}"')
        if "search" in qs:
            return Target("apify", "search", qs["search"][0], f'Apify Store actors matching "{qs["search"][0]}"')
        m = re.match(r"^/store/categories/([^/]+)", path)
        if m:
            cat = m.group(1).replace("-", "_").upper()
            return Target("apify", "category", cat, f"Apify Store · category {cat}")
        return Target("apify", "all", None, "Apify Store (all actors, by popularity)")

    if host == "marketplace.atlassian.com":
        if focus:
            return Target("atlassian", "search", focus, f'Atlassian Cloud apps matching "{focus}"')
        if "query" in qs:
            return Target("atlassian", "search", qs["query"][0], f'Atlassian Cloud apps matching "{qs["query"][0]}"')
        if "product" in qs:
            prod = qs["product"][0].lower()
            return Target("atlassian", "product", prod, f"Atlassian Marketplace · {prod} Cloud")
        m = re.match(r"^/categories/([^/]+)", path)
        if m:
            return Target("atlassian", "category", m.group(1), f"Atlassian Marketplace · {m.group(1)}")
        return Target("atlassian", "all", None, "Atlassian Cloud Marketplace (all apps, by installs)")

    if host in ("ecosystem.hubspot.com", "app.hubspot.com", "hubspot.com") and ("marketplace" in path or host == "ecosystem.hubspot.com"):
        if focus:
            return Target("hubspot", "search", focus, f'HubSpot Marketplace apps matching "{focus}"')
        if "query" in qs:
            return Target("hubspot", "search", qs["query"][0], f'HubSpot Marketplace apps matching "{qs["query"][0]}"')
        m = re.match(r"^/marketplace/apps/(?:categories/)?([a-z0-9_-]+)$", path)
        if m and m.group(1) not in ("all", "explore"):
            return Target("hubspot", "category", m.group(1), f"HubSpot Marketplace · {m.group(1)}")
        return Target("hubspot", "all", None, "HubSpot App Marketplace (all ~2,778 B2B apps)")

    raise UnsupportedURL(
        "No measured-data adapter for this URL yet. Supported: "
        + "; ".join(SUPPORTED.values())
        + ". (A generic LLM-only path is intentionally not shipped: it would be low-confidence.)"
    )
