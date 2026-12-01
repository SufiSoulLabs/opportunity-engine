"""Factor 4 — Persona-Clustered Mini-Suite Sequencer (v6.0).

Empirical motivation (measured on 19,162 real marketplace indie newcomers):
- Atlassian Cloud (≤10-app indies): no prior app ≥200 installs -> 0.69% breakout;
  has ≥1 app ≥200 installs -> 17.65% breakout (23.75× adjusted OR).
- WordPress (≤10-app indies): no prior plugin ≥1k -> 0.81%; has ≥1 plugin ≥1k -> 7.13% (8.8×).

Groups a run's surviving niches by shared buyer persona so a solo AI builder stops launching
disconnected orphan apps and instead compounds a 3-shot suite:
  Shot #1 (Free Beachhead) -> Shot #2 & #3 (Paid / Freemium Cross-Promotion to same buyer).
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

PERSONA_RULES: dict[str, list[dict]] = {
    "atlassian": [
        {
            "id": "agile_delivery",
            "name": "Jira Agile & Scrum Leads",
            "surface": "Jira Software (Sprint / Board / Backlog)",
            "cross_promo": "Embed a subtle 'More Agile tools by us' card in the Sprint/Board sidebar once teams install Shot #1.",
            "keywords": (
                "poker", "planning", "estimation", "sprint", "scrum", "time tracking", "timesheet",
                "resource", "capacity", "workload", "dependency", "dependencies", "links",
                "roadmap", "gantt", "backlog", "velocity", "burndown", "kanban", "retrospective", "story",
            ),
        },
        {
            "id": "jira_admin",
            "name": "Jira Admins & Governance Ops",
            "surface": "Jira Admin / Global Settings",
            "cross_promo": "Surface companion admin utilities inside your Global Settings configuration panel.",
            "keywords": (
                "workflow", "permission", "permissions", "audit", "backup", "security", "utilities",
                "custom field", "fields", "automation", "script", "migration", "cleanup", "bulk",
                "admin", "compliance", "sso", "archive", "governance",
            ),
        },
        {
            "id": "qa_release",
            "name": "QA & Release Engineering Teams",
            "surface": "Jira Dev Panel / Test & Release",
            "cross_promo": "Cross-link QA checklists, CI status, and release notes inside the Jira Issue Dev panel.",
            "keywords": (
                "test", "testing", "qa", "continuous integration", "ci", "cd", "deployment", "release",
                "github", "gitlab", "bitbucket", "build", "bug", "coverage", "quality", "devops",
            ),
        },
        {
            "id": "reporting_bi",
            "name": "Reporting & Analytics Leads",
            "surface": "Jira Dashboards & Confluence Charts",
            "cross_promo": "Bundle companion dashboard gadgets and export bridges under one vendor gadget shelf.",
            "keywords": (
                "dashboard", "dashboards", "gadget", "gadgets", "chart", "charts", "diagramming",
                "diagram", "report", "reporting", "analytics", "metrics", "export", "excel", "power bi", "sql",
            ),
        },
        {
            "id": "itsm_ops",
            "name": "JSM / Support & Customer Ops",
            "surface": "Jira Service Management Portal & Queues",
            "cross_promo": "Link agent productivity micro-apps directly inside the JSM Issue Agent sidebar.",
            "keywords": (
                "helpdesk", "service", "sla", "ticket", "email", "outlook", "crm", "salesforce",
                "customer", "portal", "asset", "assets", "cmdb", "slack", "teams", "sync", "two-way", "integration",
            ),
        },
        {
            "id": "confluence_docs",
            "name": "Confluence Docs & Knowledge Leads",
            "surface": "Confluence Page Macros & Space Tools",
            "cross_promo": "Add a shared '/' macro family prefix so Confluence writers discover Shot #2 automatically.",
            "keywords": (
                "confluence", "macro", "macros", "table", "template", "templates", "wiki",
                "documentation", "pdf", "scroll", "knowledge", "page", "content", "diagram",
            ),
        },
    ],
    "wordpress": [
        {
            "id": "woo_store",
            "name": "WooCommerce Store Owners",
            "surface": "WooCommerce Admin & Checkout",
            "cross_promo": "Cross-link companion store utilities in a clean non-intrusive WooCommerce settings tab.",
            "keywords": (
                "woocommerce", "woo", "checkout", "cart", "product", "shipping", "order",
                "invoice", "coupon", "payment", "subscription", "shop", "store", "inventory", "price",
            ),
        },
        {
            "id": "agency_ops",
            "name": "WP Agency & Maintenance Ops",
            "surface": "WP Admin Tools & Site Health",
            "cross_promo": "Bundle maintenance utilities (backup, SMTP, redirects, logs) for agencies managing 10+ sites.",
            "keywords": (
                "backup", "security", "cache", "speed", "migration", "staging", "admin", "role",
                "monitor", "log", "cleanup", "smtp", "email", "redirect", "login", "firewall", "database",
            ),
        },
        {
            "id": "content_seo",
            "name": "Content & SEO Publishers",
            "surface": "Block Editor (Gutenberg) & Post Meta",
            "cross_promo": "Share a clean custom block category in Gutenberg so editors discover companion blocks organically.",
            "keywords": (
                "seo", "schema", "sitemap", "blog", "post", "gallery", "slider", "table", "toc",
                "share", "social", "rss", "feed", "podcast", "video", "image", "media", "block", "elementor",
            ),
        },
        {
            "id": "leads_booking",
            "name": "Local Service, Forms & Booking Ops",
            "surface": "WP Forms, Calendars & Client Portals",
            "cross_promo": "Offer seamless 1-click integration between your Form, Booking, and CRM plugins.",
            "keywords": (
                "form", "forms", "contact", "booking", "calendar", "appointment", "event", "events",
                "membership", "lms", "course", "directory", "crm", "lead", "newsletter", "popup",
            ),
        },
    ],
    "apify": [
        {
            "id": "leadgen_sales",
            "name": "B2B Sales & Lead-Gen Ops",
            "surface": "Apify Store / Clay & Make Workflows",
            "cross_promo": "Chain Shot #1 scraper output schema directly into Shot #2 enrichment Actor via README & Make template.",
            "keywords": (
                "lead", "email", "linkedin", "apollo", "maps", "yellow", "directory", "b2b",
                "contact", "company", "crm", "sales", "phone", "business",
            ),
        },
        {
            "id": "ecom_pricing",
            "name": "E-commerce & Price Intelligence",
            "surface": "Apify Store / Retail Monitoring",
            "cross_promo": "Standardize product JSON output schema across retail Actors so buyers subscribe to the whole pack.",
            "keywords": (
                "amazon", "shopify", "ebay", "walmart", "price", "product", "review", "reviews",
                "store", "catalog", "sku", "ecommerce", "aliexpress", "etsy",
            ),
        },
        {
            "id": "real_estate_jobs",
            "name": "Real Estate, Travel & Job Aggregators",
            "surface": "Apify Store / Vertical Aggregators",
            "cross_promo": "Cross-link regional vertical scrapers sharing identical normalized listing schemas.",
            "keywords": (
                "zillow", "airbnb", "booking", "hotel", "property", "real estate", "job", "jobs",
                "indeed", "glassdoor", "flight", "travel", "rental", "apartment",
            ),
        },
        {
            "id": "ai_rag_data",
            "name": "AI / RAG & Content Pipelines",
            "surface": "Apify Store / LangChain & MCP",
            "cross_promo": "Publish companion MCP-ready extraction Actors under one clean developer profile.",
            "keywords": (
                "crawl", "markdown", "pdf", "youtube", "transcript", "news", "article", "rss",
                "rag", "llm", "ai", "web", "content", "doc",
            ),
        },
    ],
    "hubspot": [
        {
            "id": "revops_crm",
            "name": "HubSpot RevOps & CRM Admins",
            "surface": "HubSpot CRM Cards & Workflow Actions",
            "cross_promo": "Surface companion RevOps utilities inside your CRM Card sidebar & Workflow Action family.",
            "keywords": (
                "workflow", "workflows", "dedupe", "duplicate", "clean", "data", "sync", "property",
                "properties", "custom", "association", "pipeline", "deal", "deals", "import", "export",
                "sheets", "airtable", "notion", "enrich", "enrichment", "routing", "round robin", "revops",
            ),
        },
        {
            "id": "sales_outreach",
            "name": "B2B Sales & Outbound Teams",
            "surface": "HubSpot Contact/Deal Record & Sequences",
            "cross_promo": "Cross-link companion sales productivity CRM cards (calling, SMS, WhatsApp, quotes, scheduling).",
            "keywords": (
                "sales", "sms", "whatsapp", "call", "calling", "phone", "dialer", "linkedin", "outreach",
                "sequence", "meeting", "calendar", "booking", "quote", "quotes", "proposal", "esign",
                "signature", "docusign", "pandadoc", "contract", "video", "loom",
            ),
        },
        {
            "id": "marketing_attribution",
            "name": "Marketing Ops & Attribution Leads",
            "surface": "HubSpot Forms, Lists & Campaigns",
            "cross_promo": "Bundle lead-capture, webinar, form, and attribution reporting utilities for Marketing Hub teams.",
            "keywords": (
                "marketing", "form", "forms", "webinar", "event", "events", "utm", "attribution", "ads",
                "facebook", "google", "analytics", "report", "reporting", "dashboard", "newsletter",
                "email", "campaign", "landing", "popup", "survey", "nps", "abm",
            ),
        },
        {
            "id": "cs_billing_ops",
            "name": "Finance, Billing & Customer Success Ops",
            "surface": "HubSpot Service Hub, Tickets & Invoices",
            "cross_promo": "Link billing/invoice sync and customer onboarding cards right on the Company & Ticket view.",
            "keywords": (
                "invoice", "invoices", "billing", "stripe", "quickbooks", "xero", "accounting", "payment",
                "subscription", "ticket", "support", "helpdesk", "slack", "teams", "onboarding", "portal",
                "renewal", "churn", "zendesk", "intercom", "jira",
            ),
        },
    ],
}

_LANE_ORD = {"safe_entry": 0, "early_wave": 1, "caution": 2}
_BUILD_ORD = {"1-2d": 0, "1w": 1, "heavy": 2}


def _match_score(text_l: str, keywords: tuple[str, ...]) -> int:
    hits = 0
    for kw in keywords:
        if " " in kw:
            if kw in text_l:
                hits += 2
        else:
            if re.search(rf"\b{re.escape(kw)}\b", text_l):
                hits += 1
    return hits


def classify_persona(niche: dict, platform: str) -> Optional[dict]:
    """Assign a niche to its strongest buyer persona for cross-promotion clustering."""
    rules = PERSONA_RULES.get(platform) or []
    label = niche.get("label") or ""
    kws = " ".join(niche.get("keywords") or [])
    comp_titles = " ".join((c.get("title") or "") for c in (niche.get("competitors") or [])[:3])
    # Label + keywords weighted 2× over competitor titles
    primary_text = f"{label} {kws}".lower()
    secondary_text = comp_titles.lower()

    best = None
    best_sc = 0
    for rule in rules:
        p_hits = _match_score(primary_text, rule["keywords"])
        if p_hits < 1:
            continue
        sc = p_hits * 2 + _match_score(secondary_text, rule["keywords"])
        if sc > best_sc:
            best_sc = sc
            best = rule
    return best if best_sc >= 2 else None


def _build_tier(niche: dict) -> str:
    b = (niche.get("metrics") or {}).get("buildability")
    if isinstance(b, dict):
        b = b.get("tier")
    val = str(b or "").strip().upper()
    if val in ("FAST", "1-2D"):
        return "1-2d"
    if val in ("HEAVY",):
        return "heavy"
    return "1w"


def _contest_ord(val) -> int:
    s = str(val or "").upper()
    if "HIGH" in s or "OPEN" in s:
        return 0
    if "CONTEST" in s or "MOD" in s:
        return 1
    return 2


def _beachhead_key(niche: dict) -> tuple:
    """Rank best Shot #1 Free Beachhead: Safe Entry + fastest build + strongest contestability/rank."""
    m = niche.get("metrics") or {}
    lane = m.get("lane") or "caution"
    btier = _build_tier(niche)
    rank = (niche.get("ev") or {}).get("rank") or 999
    return (_LANE_ORD.get(lane, 2), _BUILD_ORD.get(btier, 1), _contest_ord(m.get("contestability")), rank)


def _paid_expansion_key(niche: dict) -> tuple:
    """Rank best Shot #2 & #3 Paid Expansion: Safe Entry + highest payoff MRR + price corridor."""
    m = niche.get("metrics") or {}
    lane = m.get("lane") or "caution"
    mrr = float((niche.get("ev") or {}).get("if_works_mrr_p50") or 0.0)
    price = float(m.get("measured_price_25u") or 0.0)
    return (_LANE_ORD.get(lane, 2), -mrr, -price)


def build_suites(run: dict, tests: Optional[list[dict]] = None) -> dict:
    """Build Factor-4 Persona Mini-Suites (Free Beachhead -> Paid Cross-Promo Sequence)."""
    platform = run.get("platform") or "atlassian"
    ranked = run.get("ranked") or []
    tests = tests or []

    # Check if user already built a beachhead on this platform in their test log
    beachhead_tests = [
        t for t in tests
        if t.get("platform") == platform and (t.get("traction_reached") == 1 or t.get("traction_reached") is True)
    ]
    has_beachhead = len(beachhead_tests) > 0

    buckets: dict[str, list[dict]] = defaultdict(list)
    meta_map: dict[str, dict] = {}
    for n in ranked:
        p = classify_persona(n, platform)
        if p:
            buckets[p["id"]].append(n)
            meta_map[p["id"]] = p

    suites = []
    for pid, members in buckets.items():
        if len(members) < 2:
            continue
        p = meta_map[pid]
        # Pick Shot #1 (best Free Beachhead) and Shot #2-3 (highest-MRR Paid Expansions)
        ordered_bh = sorted(members, key=_beachhead_key)
        shot1 = ordered_bh[0]
        rest = [m for m in members if m["label"] != shot1["label"]]
        expansions = sorted(rest, key=_paid_expansion_key)[:2]

        def _card_ref(n: dict, role: str, pricing_hint: str) -> dict:
            m = n.get("metrics") or {}
            e = n.get("ev") or {}
            return {
                "label": n["label"],
                "rank": e.get("rank"),
                "lane": m.get("lane") or "caution",
                "build_tier": _build_tier(n),
                "odds_p50": e.get("odds_p50"),
                "if_works_mrr_p50": e.get("if_works_mrr_p50"),
                "price_25u": m.get("measured_price_25u"),
                "role": role,
                "pricing_hint": pricing_hint,
            }

        seq = [
            _card_ref(
                shot1,
                "Shot #1 · Free Beachhead" if not has_beachhead else "Shot #1 · Fast Entry",
                "100% Free or Free ≤10 users (goal: 100–200 installs + 3–5 reviews fast)",
            )
        ]
        for idx, ex in enumerate(expansions, start=2):
            seq.append(
                _card_ref(
                    ex,
                    f"Shot #{idx} · Paid Expansion",
                    "Paid / Freemium — cross-promoted inside Shot #1 UI to the same buyer",
                )
            )

        safe_cnt = sum(1 for m in members if (m.get("metrics") or {}).get("lane") == "safe_entry")
        fast_cnt = sum(1 for m in members if _build_tier(m) == "1-2d")
        best_rank = min((m.get("ev") or {}).get("rank") or 999 for m in members)
        suites.append({
            "id": pid,
            "persona": p["name"],
            "surface": p["surface"],
            "cross_promo": p["cross_promo"],
            "niche_count": len(members),
            "safe_count": safe_cnt,
            "fast_build_count": fast_cnt,
            "best_rank": best_rank,
            "sequence": seq,
        })

    # Rank suites with the most Safe Entry + fastest builds + highest-ranked niches first
    suites.sort(key=lambda s: (-s["safe_count"], -s["fast_build_count"], s["best_rank"], -s["niche_count"]))

    evidence = (
        "Measured on 1,976 Atlassian Cloud indie newcomers (≤10 apps): vendors with 0 prior apps ≥200 installs "
        "hit 200+ installs only 0.69% of the time vs 17.65% once they have 1 beachhead app (23.75× adjusted OR; "
        "mixed vendor skill + real in-app cross-promotion). WordPress replicates the same jump (0.81% → 7.13%, 8.8×)."
    )
    return {
        "platform": platform,
        "has_beachhead": has_beachhead,
        "beachhead_count": len(beachhead_tests),
        "beachhead_status": (
            f"{len(beachhead_tests)} active beachhead(s) logged — ready for Paid Suite cross-promotion!"
            if has_beachhead
            else "0 beachheads logged yet — start Shot #1 as a 100% Free or 10-user-free utility in one persona below."
        ),
        "evidence_note": evidence,
        "suites": suites[:4],
    }
