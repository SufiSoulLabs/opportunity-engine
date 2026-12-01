"""Cross-CRM Arbitrage Radar (v9.0).

Finds high-odds solo-buildable CRM micro-tools by cross-referencing:
  1. HubSpot App Marketplace (~2,777 apps) — MEASURED company install counts (proves real B2B demand).
  2. Zoho CRM Marketplace (~1,255 extensions, 350k+ companies, India-native payouts) — 100%-coverage supply vacuum.
  3. Pipedrive Marketplace (~546 apps, 100k+ sales teams) — 100%-coverage supply vacuum.

Zero LLM scoring, zero fabricated Zoho/Pipedrive installs, strictly isolated from Stage-1 EV/backtests.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Optional

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Platform & generic marketing noise stripped BEFORE TF-IDF so similarity compares pure job-to-be-done.
PLATFORM_STOP = {
    "hubspot", "zoho", "pipedrive", "crm", "app", "apps", "extension", "extensions",
    "plugin", "plugins", "integration", "integrations", "integrate", "integrates",
    "tool", "tools", "for", "with", "and", "the", "your", "into", "from", "that",
    "this", "using", "use", "easily", "simple", "simply", "automatically", "automatic",
    "automate", "automated", "automation", "data", "platform", "solution", "solutions",
    "business", "sales", "marketing", "team", "teams", "customer", "customers",
    "manage", "management", "create", "update", "updates", "send", "sync", "syncs",
    "connect", "connects", "directly", "inside", "within", "native", "natively",
    "hub", "cloud", "system", "actions", "action", "workflow", "workflows", "records",
    "record", "based", "real", "time", "fast", "best", "free", "pro", "plus", "more",
    "help", "helps", "make", "makes", "get", "keep", "save", "hours", "clicks",
    "click", "every", "all", "new", "custom", "easy", "one", "two", "way", "any",
    "seamlessly", "instantly", "effortlessly", "smarter", "powerful", "advanced",
}

# Known giant third-party SaaS brands & heavy SaaS categories a solo builder should NOT try to clone.
EXTERNAL_SAAS_PAT = re.compile(
    r"\b("
    r"zoom|slack|microsoft teams|google meet|gmail|outlook|office 365|calendly|acuity|"
    r"typeform|jotform|surveymonkey|videoask|tally|gravity forms|wpforms|"
    r"mailchimp|klaviyo|sendgrid|mailgun|brevo|activecampaign|constant contact|litmus|customer\.io|"
    r"shopify|woocommerce|magento|bigcommerce|stripe|paypal|quickbooks|xero|netsuite|sage|freshbooks|chargebee|paddle|"
    r"salesforce|dynamics 365|zoho|pipedrive|zendesk|freshdesk|intercom|drift|front|helpscout|jira|asana|trello|monday\.com|clickup|notion|airtable|smartsheet|coda|"
    r"docusign|pandadoc|hellosign|dropbox sign|boldsign|adobe sign|proposify|qwilr|"
    r"dropbox|box\.com|onedrive|sharepoint|google drive|google calendar|google ads|facebook|meta ads|linkedin|instagram|tiktok|twitter|youtube|pinterest|"
    r"zapier|make\.com|integromat|tray\.io|workato|mulesoft|celigo|fivetran|hightouch|census|segment|mixpanel|amplitude|ga4|"
    r"twilio|aircall|ringcentral|justcall|cloudtalk|8x8|dialpad|five9|vonage|kixie|orum|phoneburner|toky|miitel|krispcall|openphone|callrail|callhippo|exotel|knowlarity|"
    r"gong|chorus|avoma|fireflies|fathom|otter\.ai|fellow|claap|bluedot|demodesk|grain|loom|vidyard|wistia|vimeo|ewebinar|webinarjam|demio|livestorm|eventbrite|"
    r"apollo\.io|zoominfo|lusha|clearbit|cognism|6sense|demandbase|clay|phantombuster|dripify|expandi|lemlist|smartlead|instantly|outreach|salesloft|woodpecker|"
    r"wordpress|webflow|wix|squarespace|figma|canva|miro|lucidchart|github|gitlab|bitbucket|aws|snowflake|databricks|tableau|power bi|looker|"
    r"whatsapp|telegram|wechat|viber|line|messenger|snapaddy|blinq|hihello|popl|factors\.ai|introw|origami|clearout|zerobounce|neverbounce|mailfloss|bubble|transjt|"
    r"ulgebra|unific|piesync|syncsmart|trujay|import2"
    r")\b",
    re.I,
)

HEAVY_CATEGORY_PAT = re.compile(
    r"\b("
    r"voip|cloud phone|virtual phone|ip phone|pbx|call center|power dialer|auto dialer|dial contacts|"
    r"meeting assistant|ai note taker|meeting notes|call recording|conversation intelligence|revenue intelligence|"
    r"webinar|digital business card|trade show|field sales|event management|"
    r"partner portal|\bprm\b|\bcpq\b|\babm\b|account-based marketing|attribution platform|"
    r"linkedin outreach|cold email|email marketing platform|sms marketing|e-?sign(?:ature)?|sign contracts|send contracts|"
    r"soc 2|hipaa|website theme|vibe code|lead capture app|caller id|transactional emails?|"
    r"landing pages?|quizzes|popups|funnels|sales training|sales playbook|coach reps|"
    r"payment,\s*billing|deal to cash|billing and invoicing|30\+\s*channels"
    r")\b",
    re.I,
)

# Connector phrasing where an external SaaS product is bridging into HubSpot.
CONNECTOR_DESC_PAT = re.compile(
    r"\b(connect|integrate|bring|embed|send|sync|log)\s+(?:your\s+)?[A-Z][A-Za-z0-9\.\-]{2,}\s+(?:leads|data|events|calls|messages|contacts|forms|meetings|responses|invoices|orders)?\s*(?:with|to|into|and)\s+hubspot\b"
)

# Positive signals that an app is a genuine CRM-native workflow/admin micro-tool.
NATIVE_UTILITY_PAT = re.compile(
    r"\b("
    r"dedup\w*|duplicat\w*|clone\w*|cloner|export\w*|bulk|audit\w*|backup\w*|back up|"
    r"clean\w*|standardiz\w*|format\w*|merg\w*|associat\w*|round[\s-]robin|rout\w*|"
    r"calculat\w*|formula\w*|split[\s-]?test\w*|a/b[\s-]?test\w*|multivariate|"
    r"org[\s-]?chart|hierarchy|kanban|gantt|timeline|checklist\w*|sticky note|"
    r"property|properties|custom object\w*|line item\w*|attach\w*|upload\w*|"
    r"qr[\s-]?code\w*|uuid\w*|incremental code|barcode|currenc\w*|exchange rate|"
    r"vlookup|lookup|date(?:time)?|timezone|countdown|sla\b|timer|approv\w*|"
    r"validat\w*|address|geocode|zip code|postcode|archive|purge|gdpr|anonymiz\w*|redact|"
    r"rollback|undo|diff|compare|snapshot|changelog|webhook|http request|json|cron|"
    r"pdf\b|document generation|report\w*|csv\b|excel|sheet|commission|quota|rollup|aggregate|"
    r"portal|workflow|mapping|documentation|rename|tagger|auto-?tag|pin|note|replicat\w*|migrat\w*"
    r")\b",
    re.I,
)

CRM_OBJECT_PAT = re.compile(
    r"\b(deal|deals|contact|contacts|company|companies|ticket|tickets|property|properties|"
    r"portal|workflow|workflows|record|records|object|objects|pipeline|conversation|conversations|"
    r"line item|line items|association|associations|list|lists|note|notes|task|tasks|hubspot|crm)\b",
    re.I,
)

MEDIUM_BUILD_PAT = re.compile(
    r"\b(dedup\w*|org[\s-]?chart|hierarchy|pdf\b|document generation|database|sql|bigquery|postgres|"
    r"lead routing|routing infrastructure|migration|migrator|help desk|custom object\w*|commission|quota|sla\b|kanban|gantt)\b",
    re.I,
)

# Canonical CRM vocabulary normalization so HubSpot "property" matches Zoho/Pipedrive "field", etc.
CRM_SYNONYMS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(dedup\w*|de-?duplicat\w*|(?:merge|find|identify|detect|remove|clean)\s+duplicates?|duplicate\s+(?:checker|finder|detector|merger|manager|contacts?|records?|leads?))\b", re.I), "deduplicate"),
    (re.compile(r"\b(clon\w*|deal\s+duplicator|ticket\s+duplicator|contact\s+duplicator|duplicat(?:e|or|ing)\s+(?:a\s+|any\s+|your\s+|hubspot\s+)?(?:deals?|records?|tickets?|contacts?|quotes?|workflows?))\b", re.I), "clone_record"),
    (re.compile(r"\b(properties|property|custom fields?|fields?)\b", re.I), "crm_field"),
    (re.compile(r"\b(organizations?|accounts?|companies|company)\b", re.I), "crm_company"),
    (re.compile(r"\b(persons?|people|contacts?|leads?)\b", re.I), "crm_contact"),
    (re.compile(r"\b(deals?|opportunities|opportunity|potentials?)\b", re.I), "crm_deal"),
    (re.compile(r"\b(tickets?|cases?)\b", re.I), "crm_ticket"),
    (re.compile(r"\b(portals?|instances?|workspaces?)\b", re.I), "crm_workspace"),
    (re.compile(r"\b(split[\s-]?test\w*|a/b[\s-]?test\w*|ab[\s-]?test\w*|multivariate)\b", re.I), "split_test"),
    (re.compile(r"\b(org[\s-]?charts?|orgchart\w*|account hierarchy|company hierarchy|parent[\s-]child)\b", re.I), "org_chart"),
    (re.compile(r"\b(round[\s-]robin|lead routing|lead assignment|auto[\s-]assign\w*|deal routing)\b", re.I), "lead_routing"),
    (re.compile(r"\b(qr[\s-]?codes?|qrcode\w*)\b", re.I), "qr_code"),
    (re.compile(r"\b(line[\s-]?items?|products?\s+and\s+bundles?)\b", re.I), "line_item"),
    (re.compile(r"\b(custom[\s-]?objects?)\b", re.I), "custom_object"),
    (re.compile(r"\b(currenc\w*|exchange[\s-]?rates?|fx[\s-]?rates?)\b", re.I), "currency_rate"),
    (re.compile(r"\b(back[\s-]?ups?|backup\w*|back\s+up)\b", re.I), "crm_backup"),
    (re.compile(r"\b(vlookup|lookup table\w*)\b", re.I), "vlookup"),
    (re.compile(r"\b(calculat\w*|formulas?|date[\s-]?math|business days?)\b", re.I), "calculator"),
    (re.compile(r"\b(format\w*|standardiz\w*|cleanse|data[\s-]?clean\w*)\b", re.I), "format_clean"),
    (re.compile(r"\b(associat\w*)\b", re.I), "association"),
    (re.compile(r"\b(audit\w*|health[\s-]?check\w*|workflow mapping|configuration logs?)\b", re.I), "crm_audit"),
    (re.compile(r"\b(conversations?\s+export|export\s+conversations?|chat\s+export|inbox\s+export)\b", re.I), "conversation_export"),
    (re.compile(r"\b(attach(?:ment)?s?\s+(?:files?|from\s+form|in\s+crm_field)|file\s+attach\w*)\b", re.I), "file_attachment"),
    (re.compile(r"\b(bulk[\s-]?upload\w*|bulk[\s-]?import\w*|mass[\s-]?upload\w*|bulk[\s-]?creat\w*|bulk\s+crm_field)\b", re.I), "bulk_upload"),
    (re.compile(r"\b(pdf\s+generat\w*|document\s+generat\w*|generate\s+(?:pdfs?|invoices?|quotes?|documents?))\b", re.I), "pdf_generator"),
    (re.compile(r"\b(http\s+requests?|custom\s+api|webhook\w*)\b", re.I), "webhook_api"),
    (re.compile(r"\b(address\s+(?:autocomplete|lookup|validat\w*|manager|verif\w*))\b", re.I), "address_lookup"),
    (re.compile(r"\b(add\s+to\s+calendar|calendar\s+links?|ics\s+file)\b", re.I), "calendar_link"),
]

# Compound canonical job tags that unambiguously identify a workflow job on their own.
STRONG_JOB_TAGS = {
    "deduplicate", "clone_record", "split_test", "org_chart", "lead_routing",
    "qr_code", "line_item", "custom_object", "currency_rate", "crm_backup",
    "vlookup", "calculator", "format_clean", "crm_audit", "conversation_export",
    "file_attachment", "bulk_upload", "pdf_generator", "webhook_api",
    "address_lookup", "calendar_link",
}


def normalize_job_text(text: str) -> str:
    """Normalize CRM vocabulary & strip platform brand names so cross-store matching compares pure JTBD."""
    s = (text or "").strip()
    for pat, repl in CRM_SYNONYMS:
        s = pat.sub(f" {repl} ", s)
    s = re.sub(r"[^a-zA-Z0-9_]+", " ", s.lower())
    toks = [t for t in s.split() if len(t) >= 2 and t not in PLATFORM_STOP]
    return " ".join(toks)


def is_native_micro_tool(app: dict, min_installs: int = 150) -> tuple[bool, str, str]:
    """Return (is_solo_buildable_native_tool, buildability, rationale) for a HubSpot app."""
    if app.get("builtByHubSpot"):
        return False, "", "Built by HubSpot"
    installs = int(app.get("installs") or 0)
    if installs < min_installs:
        return False, "", f"Below {min_installs} installs"

    name = (app.get("name") or "").strip()
    desc = (app.get("description") or "").strip()
    wf = " ".join(app.get("workflowActions") or [])
    txt = f"{name} {desc} {wf}"

    if not name:
        return False, "", "Empty name"
    # Exclude non-ASCII-heavy localized telephony/regional SaaS listings
    non_ascii = sum(1 for ch in desc if ord(ch) > 127)
    if desc and non_ascii / max(len(desc), 1) > 0.25:
        return False, "", "Non-English regional app"

    # Drop giant external SaaS connectors & heavy platforms
    if EXTERNAL_SAAS_PAT.search(name) or EXTERNAL_SAAS_PAT.search(desc):
        return False, "", "External SaaS connector"
    if HEAVY_CATEGORY_PAT.search(txt):
        return False, "", "Heavy external SaaS / telephony / AI-recorder category"
    if CONNECTOR_DESC_PAT.search(desc):
        return False, "", "Third-party SaaS bridge"

    # Require BOTH a native CRM utility signal AND a CRM object/workflow anchor
    has_utility_title = bool(NATIVE_UTILITY_PAT.search(name))
    has_utility_any = has_utility_title or bool(NATIVE_UTILITY_PAT.search(desc)) or bool(NATIVE_UTILITY_PAT.search(wf))
    has_crm_obj = bool(CRM_OBJECT_PAT.search(txt))
    if not (has_utility_any and has_crm_obj):
        return False, "", "Not a CRM-native workflow utility"

    # Extra precision check: if the title is a single opaque brand name with no utility word,
    # require strong native job tag in the normalized description (drops random funded SaaS brands).
    norm_full = normalize_job_text(txt)
    norm_toks = set(norm_full.split())
    if not has_utility_title and not (norm_toks & STRONG_JOB_TAGS):
        return False, "", "Opaque brand name without clear native micro-tool job"

    build = "MEDIUM (3-5d)" if MEDIUM_BUILD_PAT.search(txt) else "FAST (1-2d)"
    why = (
        "Pure CRM API / workflow utility — zero external infra, shippable by a solo builder with AI in 1-2 days."
        if build.startswith("FAST")
        else "Self-contained CRM utility with custom UI or bulk engine — buildable by a solo builder with AI in 3-5 days."
    )
    return True, build, why


def _cluster_hubspot_workflows(tools: list[dict]) -> list[dict]:
    """Group near-duplicate HubSpot native utilities into clean workflow themes."""
    if not tools:
        return []
    tools_sorted = sorted(tools, key=lambda a: -int(a.get("installs") or 0))
    docs = [t["_norm"] for t in tools_sorted]
    if len(docs) == 1:
        clusters = [[0]]
    else:
        vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1, max_features=3000)
        X = vec.fit_transform(docs)
        sim = cosine_similarity(X)
        used = set()
        clusters = []
        for i in range(len(tools_sorted)):
            if i in used:
                continue
            group = [i]
            used.add(i)
            tags_i = set(docs[i].split()) & STRONG_JOB_TAGS
            for j in range(i + 1, len(tools_sorted)):
                if j in used:
                    continue
                tags_j = set(docs[j].split()) & STRONG_JOB_TAGS
                shared_strong = tags_i & tags_j
                if sim[i, j] >= 0.34 or (shared_strong and sim[i, j] >= 0.18):
                    group.append(j)
                    used.add(j)
            clusters.append(group)

    out = []
    for grp in clusters:
        members = [tools_sorted[idx] for idx in grp]
        lead = members[0]
        total_inst = sum(int(m.get("installs") or 0) for m in members)
        rated = [m for m in members if m.get("rating") is not None and int(m.get("num_ratings") or 0) > 0]
        avg_rating = round(sum(float(m["rating"]) for m in rated) / len(rated), 2) if rated else None
        total_revs = sum(int(m.get("num_ratings") or 0) for m in members)
        fast_cnt = sum(1 for m in members if m["_build"].startswith("FAST"))
        build = "FAST (1-2d)" if fast_cnt >= (len(members) / 2) else "MEDIUM (3-5d)"
        why = members[0]["_why"]
        combined_norm = " ".join(m["_norm"] for m in members)
        core_tags = sorted(set(combined_norm.split()) & STRONG_JOB_TAGS)
        out.append({
            "workflow_title": lead["name"],
            "workflow_desc": lead.get("description") or "",
            "hubspot_installs": total_inst,
            "hubspot_rating": avg_rating,
            "hubspot_reviews": total_revs,
            "hubspot_apps": [
                {
                    "name": m["name"],
                    "installs": int(m.get("installs") or 0),
                    "rating": m.get("rating"),
                    "num_ratings": int(m.get("num_ratings") or 0),
                    "url": m.get("url") or "",
                    "description": m.get("description") or "",
                }
                for m in members[:5]
            ],
            "hubspot_app_count": len(members),
            "buildability": build,
            "build_why": why,
            "core_tags": core_tags,
            "_norm": combined_norm,
        })
    return out


def _months_old(iso_date: Optional[str]) -> Optional[float]:
    if not iso_date:
        return None
    try:
        dt = datetime.strptime(str(iso_date)[:10], "%Y-%m-%d").date()
        return max(0.0, (date.today() - dt).days / 30.44)
    except ValueError:
        return None


def _evaluate_store_vacuum(
    wf: dict,
    wf_vec,
    target_apps: list[dict],
    target_vecs,
    target_norms: list[str],
    store: str,
) -> dict:
    """Measure exact rival count and supply-vacuum status on one target CRM store (zoho or pipedrive)."""
    if not target_apps:
        return {
            "store": store,
            "status": "wide_open",
            "status_label": "WIDE OPEN (0 rivals)",
            "rival_count": 0,
            "rivals": [],
            "summary": "0 matching apps found in the full store catalog.",
        }

    sims = cosine_similarity(wf_vec, target_vecs)[0]
    wf_tags = set(wf.get("core_tags") or [])
    # Distinct content tokens (excluding generic crm_object tokens) for overlap guard
    obj_toks = {"crm_field", "crm_company", "crm_contact", "crm_deal", "crm_ticket", "crm_workspace"}
    wf_job_toks = {t for t in wf["_norm"].split() if t not in obj_toks and len(t) >= 3}

    matches = []
    for idx, app in enumerate(target_apps):
        s = float(sims[idx])
        t_toks = set(target_norms[idx].split())
        title_toks = set(normalize_job_text(app.get("title") or "").split())
        shared_title_strong = wf_tags & title_toks
        shared_any_strong = wf_tags & t_toks
        job_overlap = (len(wf_job_toks & t_toks) / max(1, min(len(wf_job_toks), 5))) if wf_job_toks else 0.0

        # Ignore unrelated telephony/real-estate apps unless the workflow itself is about phone/real-estate
        t_title_l = (app.get("title") or "").lower()
        if any(w in t_title_l for w in ("phone", "voip", "dialer", "property listing", "real estate", "mortgage", "loan")):
            if not any(w in wf["workflow_title"].lower() for w in ("phone", "dial", "mortgage", "loan", "real estate")):
                continue

        is_match = (
            s >= 0.25
            or (bool(shared_title_strong) and s >= 0.10)
            or (bool(shared_any_strong) and s >= 0.20)
            or (job_overlap >= 0.65 and s >= 0.16)
        )
        if is_match:
            matches.append((s, app))

    matches.sort(key=lambda x: (-int(x[1].get("num_ratings") or 0), -x[0]))
    rivals = [
        {
            "title": m.get("title") or "",
            "tagline": m.get("tagline") or "",
            "rating": m.get("rating"),
            "num_ratings": int(m.get("num_ratings") or 0),
            "pricing": m.get("pricing") or "",
            "published_date": m.get("published_date"),
            "url": m.get("url") or "",
            "similarity": round(sim_val, 2),
        }
        for sim_val, m in matches[:5]
    ]

    n = len(matches)
    if n == 0:
        return {
            "store": store,
            "status": "wide_open",
            "status_label": "WIDE OPEN (0 rivals)",
            "rival_count": 0,
            "rivals": [],
            "summary": f"0 matching apps found across all {len(target_apps):,} listings!",
        }

    top_revs = max(r["num_ratings"] for r in rivals)
    strong_rivals = [
        r for r in rivals
        if (r["num_ratings"] >= 10 and (r["rating"] is None or r["rating"] >= 4.2))
        or (r["num_ratings"] >= 15 and (r["rating"] is None or r["rating"] >= 3.8))
    ]
    all_weak = all(
        r["num_ratings"] < 5 or (r["rating"] is not None and r["rating"] < 4.0)
        for r in rivals
    )
    stale_weak = all(
        r["num_ratings"] < 5 and ((_months_old(r.get("published_date")) or 0) >= 18)
        for r in rivals
    )

    if strong_rivals or (n >= 4 and top_revs >= 5):
        status = "contested"
        label = f"CONTESTED ({n} rivals)"
        top = rivals[0]
        r_txt = f"{top['rating']:.1f}★" if top["rating"] is not None else "unrated"
        summary = f"{n} matching apps; strongest is {top['title']} ({r_txt}, {top['num_ratings']} reviews)."
    elif all_weak or stale_weak or n <= 2:
        status = "weak_field"
        label = f"WEAK FIELD ({n} rival{'s' if n != 1 else ''})"
        top = rivals[0]
        r_txt = f"{top['rating']:.1f}★" if top["rating"] is not None else "unrated"
        summary = f"Only {n} light match{'es' if n != 1 else ''}; top is {top['title']} ({r_txt}, {top['num_ratings']} reviews)."
    else:
        status = "contested"
        label = f"CONTESTED ({n} rivals)"
        top = rivals[0]
        r_txt = f"{top['rating']:.1f}★" if top["rating"] is not None else "unrated"
        summary = f"{n} matching apps; leader {top['title']} ({r_txt}, {top['num_ratings']} reviews)."

    return {
        "store": store,
        "status": status,
        "status_label": label,
        "rival_count": n,
        "rivals": rivals,
        "summary": summary,
    }


def _build_arbitrage_pitch(wf: dict, target_store: str, vacuum: dict) -> dict:
    """Generate copy-ready Reverse-SaaS client pitch + Zoho/Pipedrive Partner outreach email."""
    store_name = "Zoho CRM" if target_store == "zoho" else "Pipedrive"
    partner_url = (
        "https://www.zoho.com/partners/find-partner.html"
        if target_store == "zoho"
        else "https://www.pipedrive.com/en/marketplace/partners"
    )
    partner_label = "Zoho Partners Directory" if target_store == "zoho" else "Pipedrive Solutions Partners"
    proof = wf["hubspot_apps"][0]
    proof_name = proof["name"]
    hs_inst = wf["hubspot_installs"]
    gap_phrase = (
        f"zero native extensions on {store_name} Marketplace right now"
        if vacuum["rival_count"] == 0
        else f"only {vacuum['rival_count']} lightly-reviewed option{'s' if vacuum['rival_count'] != 1 else ''} on {store_name} right now"
    )
    fee = 500 if wf["buildability"].startswith("FAST") else 750

    clean_desc = re.sub(r"\bHubSpot\b", store_name, wf["workflow_desc"][:110].rstrip("."), flags=re.I)
    client_pitch = (
        f"Hi [Name] — quick question for your {store_name} setup: how is your team handling "
        f"\"{wf['workflow_title']}\" ({clean_desc}) today?\n\n"
        f"Over {hs_inst:,} B2B companies pay for this exact utility on HubSpot ({proof_name}), "
        f"yet there are {gap_phrase}.\n\n"
        f"I build lightweight native {store_name} extensions. I can ship a clean, zero-bloat version for your portal "
        f"in 48 hours for a one-time ${fee} setup fee — you get a lifetime free license, and I keep the IP to publish it on the {store_name} Marketplace."
    )
    partner_pitch = (
        f"Subject: 48-hour {store_name} micro-extension builder for your clients\n\n"
        f"Hi [Partner Name],\n\n"
        f"I noticed your agency implements {store_name}. One gap I keep seeing for RevOps teams migrating from HubSpot is "
        f"\"{wf['workflow_title']}\" ({hs_inst:,}+ companies use it on HubSpot, but there are {gap_phrase}).\n\n"
        f"Whenever a client asks for a small native {store_name} utility that isn't worth burning your consultants' hours on, "
        f"send them my way: I ship a clean native extension in 48 hours, give your agency free client installs, and pay a 25% recurring rev-share once it's live on the Marketplace.\n\n"
        f"Want me to send a 60-second demo of what I'm building for {wf['workflow_title']}?"
    )
    return {
        "target_store": target_store,
        "store_name": store_name,
        "fixed_fee_usd": fee,
        "partner_directory_url": partner_url,
        "partner_directory_label": partner_label,
        "india_payout_note": (
            "Zoho Marketplace supports Indian developers & GST/INR payouts natively (Chennai-headquartered)."
            if target_store == "zoho"
            else "Pipedrive apps bill externally via LemonSqueezy / Paddle / Dodo Payments (works cleanly from India with ₹0 upfront)."
        ),
        "client_pitch": client_pitch,
        "partner_pitch": partner_pitch,
    }


def find_crm_arbitrage(
    hubspot_apps: list[dict],
    zoho_apps: list[dict],
    pipedrive_apps: list[dict],
    target_store: str = "both",
    min_hs_installs: int = 150,
    include_contested: bool = False,
    limit: int = 40,
) -> dict:
    """Rank proven HubSpot native micro-tools by empty/weak shelf space on Zoho CRM & Pipedrive."""
    target = (target_store or "both").lower().strip()
    if target not in ("both", "zoho", "pipedrive"):
        target = "both"

    native_tools = []
    for app in hubspot_apps:
        ok, build, why = is_native_micro_tool(app, min_installs=min_hs_installs)
        if not ok:
            continue
        txt = f"{app.get('name', '')} {app.get('name', '')} {app.get('description', '')} {' '.join(app.get('workflowActions') or [])}"
        norm = normalize_job_text(txt)
        if not norm:
            continue
        native_tools.append({**app, "_norm": norm, "_build": build, "_why": why})

    workflows = _cluster_hubspot_workflows(native_tools)

    zoho_norms = [
        normalize_job_text(f"{a.get('title', '')} {a.get('title', '')} {a.get('tagline', '')} {a.get('category', '')}")
        for a in zoho_apps
    ]
    pd_norms = [
        normalize_job_text(
            f"{a.get('title', '')} {a.get('title', '')} {a.get('tagline', '')} "
            f"{(a.get('description') or '')[:260]} {' '.join(a.get('categories') or [])}"
        )
        for a in pipedrive_apps
    ]
    wf_norms = [w["_norm"] for w in workflows]

    all_docs = wf_norms + zoho_norms + pd_norms
    if workflows and all_docs:
        vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1, max_features=12000)
        X = vec.fit_transform(all_docs)
        n_wf = len(wf_norms)
        n_zo = len(zoho_norms)
        X_wf = X[:n_wf]
        X_zo = X[n_wf:n_wf + n_zo] if n_zo else None
        X_pd = X[n_wf + n_zo:] if pd_norms else None
    else:
        X_wf = X_zo = X_pd = None

    vac_mult = {"wide_open": 2.2, "weak_field": 1.35, "contested": 0.35}
    gaps = []
    counts = {
        "zoho_wide_open": 0,
        "zoho_weak": 0,
        "pipedrive_wide_open": 0,
        "pipedrive_weak": 0,
    }

    for i, wf in enumerate(workflows):
        zo_eval = _evaluate_store_vacuum(wf, X_wf[i], zoho_apps, X_zo, zoho_norms, "zoho")
        pd_eval = _evaluate_store_vacuum(wf, X_wf[i], pipedrive_apps, X_pd, pd_norms, "pipedrive")

        if zo_eval["status"] == "wide_open":
            counts["zoho_wide_open"] += 1
        elif zo_eval["status"] == "weak_field":
            counts["zoho_weak"] += 1
        if pd_eval["status"] == "wide_open":
            counts["pipedrive_wide_open"] += 1
        elif pd_eval["status"] == "weak_field":
            counts["pipedrive_weak"] += 1

        build_m = 1.25 if wf["buildability"].startswith("FAST") else 0.90
        dem_s = math.log1p(max(1, wf["hubspot_installs"]))
        zo_score = round(vac_mult[zo_eval["status"]] * build_m * dem_s * 10.0, 1)
        pd_score = round(vac_mult[pd_eval["status"]] * build_m * dem_s * 10.0, 1)

        if target == "zoho":
            best_store, best_eval, score = "zoho", zo_eval, zo_score
        elif target == "pipedrive":
            best_store, best_eval, score = "pipedrive", pd_eval, pd_score
        else:
            # Prefer whichever twin store has the emptier shelf; break ties toward Zoho (3.5x bigger market + India billing)
            if zo_score >= pd_score:
                best_store, best_eval, score = "zoho", zo_eval, zo_score
            else:
                best_store, best_eval, score = "pipedrive", pd_eval, pd_score

        if not include_contested and best_eval["status"] == "contested":
            continue

        item = {
            "workflow_title": wf["workflow_title"],
            "workflow_desc": wf["workflow_desc"],
            "hubspot_installs": wf["hubspot_installs"],
            "hubspot_rating": wf["hubspot_rating"],
            "hubspot_reviews": wf["hubspot_reviews"],
            "hubspot_apps": wf["hubspot_apps"],
            "hubspot_app_count": wf["hubspot_app_count"],
            "buildability": wf["buildability"],
            "build_why": wf["build_why"],
            "best_store": best_store,
            "best_status": best_eval["status"],
            "best_status_label": best_eval["status_label"],
            "arbitrage_score": score,
            "zoho": zo_eval,
            "pipedrive": pd_eval,
            "pitch": _build_arbitrage_pitch(wf, best_store, best_eval),
        }
        gaps.append(item)

    status_rank = {"wide_open": 0, "weak_field": 1, "contested": 2}
    gaps.sort(key=lambda g: (status_rank[g["best_status"]], -g["arbitrage_score"], -g["hubspot_installs"]))

    return {
        "target": target,
        "catalogs": {
            "hubspot_total": len(hubspot_apps),
            "hubspot_native_tools": len(native_tools),
            "hubspot_workflows": len(workflows),
            "zoho_total": len(zoho_apps),
            "pipedrive_total": len(pipedrive_apps),
        },
        "summary": counts,
        "gaps": gaps[:limit],
        "honesty_note": (
            "HubSpot installs are measured live company counts. Zoho CRM (1,255 extensions) and Pipedrive (546 apps) "
            "do not publish raw install counts, so they are used strictly for 100%-coverage supply vacuum & review strength — never fabricated installs."
        ),
    }
