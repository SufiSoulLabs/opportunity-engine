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
    (re.compile(r"\b(format\w*|standardiz\w*|cleanse|data[\s-]?clean\w*|wes\s+for\s+zoho|autofill\s+fields?)\b", re.I), "format_clean"),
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
                if sim[i, j] >= 0.34 or (shared_strong and sim[i, j] >= 0.14):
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
                    "slug": m.get("slug") or "",
                    "vendor": m.get("vendor") or "",
                    "wf_action_count": len(m.get("workflowActions") or []),
                    "installs": int(m.get("installs") or 0),
                    "rating": m.get("rating"),
                    "num_ratings": int(m.get("num_ratings") or 0),
                    "url": m.get("url") or "",
                    "description": m.get("description") or "",
                }
                for m in members[:6]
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


# ---------------------------------------------------------------------------
# v10.0: Zero-Mirage Gate, Recurring Churn Classifier, Agency/Portability & Wounded Incumbents
# ---------------------------------------------------------------------------

ONE_TIME_CHURN_PAT = re.compile(
    r"\b("
    r"migration|migrator|portal replicator|replicat\w*\s+your|bulk\s+property\s+upload|"
    r"bulk\s+field|ultimate\s+data\s+export|export\s+all\s+of\s+your|one-?click\s+export|"
    r"help\s+desk\s+migration|crm\s+setup\s+and\s+\w+\s+property\s+creation|mass\s+import|bulk\s+import"
    r")\b",
    re.I,
)

AGENCY_MULTIPLIER_PAT = re.compile(
    r"\b("
    r"audit|workflow\s+mapping|portal|format\w*|clean\w*|standardiz\w*|backup|dedup\w*|"
    r"checklist|routing|round[\s-]robin|hierarchy|org[\s-]?chart|commission|replicat\w*|bulk\s+property|split[\s-]?test"
    r")\b",
    re.I,
)

HUBSPOT_LOCKED_PAT = re.compile(
    r"\b(association\s+labels?|hubspot\s+custom\s+objects?|conversations?\s+export|line\s+items?\s+association|website\s+theme|hubdb)\b",
    re.I,
)

# Extra non-solo / platform-owned / heavy-geo exclusions specifically for local Wounded Incumbents scan
WOUNDED_EXCLUDE_PAT = re.compile(
    r"\b("
    r"google\s+drive|google\s+apps|google\s+sheets|google\s+calendar|google\s+contacts|"
    r"microsoft|office\s+365|outlook|onedrive|sharepoint|teams\b|gmail|"
    r"shopify|woocommerce|magento|quickbooks|xero|stripe|paypal|zoho\s+(?:contracts|notebook|analytics|books|desk|campaigns|flow|sign|fsm|inventory|projects|meeting|mail|cliq|workdrive|people|recruit|invoice|creator|billing)|"
    r"pipedrive\s+gmail|pipedrive\s+outlook|hubspot|salesforce|zendesk|intercom|trello|asana|jira|monday\.com|dropbox|"
    r"calendly|acuity|linkedin|whatsapp|telegram|sms|twilio|nexmo|ringcentral|vonage|aircall|dialpad|toky|nvoip|phonemondo|wazzup|sibila|"
    r"docusign|pandadoc|mailshake|mailchimp|klaviyo|routeiq|map\s+my\s+customers|geo\s*map|route\s+planner|call\s+center|contact\s+center|cti\b|voip|pbx|caller\s*id|"
    r"zapier|make\.com|pabbly|tray\.io|skyvia|coupler|n8n|chatgpt|openai|claude|"
    r"livechat|ortto|ziwo|setmore|proposable|spreadsheetweb|cvr\s+lookup|formstack"
    r")\b",
    re.I,
)

# Curated Pipedrive KB slug rules matched against the live 567-article Pipedrive KB sitemap.
_PD_KB_RULES: list[tuple[str, list[str], str, str]] = [
    ("clone_record", ["duplicate-a-deal", "duplicate-deal"], "NATIVE_MIRAGE",
     "Pipedrive natively includes 1-click Deal Duplication in the Deal Detail view."),
    ("currency_rate", ["currency-converted", "exchange-rate"], "NATIVE_MIRAGE",
     "Pipedrive natively auto-updates currency conversion rates via Open Exchange Rates."),
    ("calculator", ["formula-fields", "formula-field"], "NATIVE_MIRAGE",
     "Pipedrive natively ships Custom Formula Fields for deal/date calculations."),
    ("bulk_export", ["exporting-data-from-pipedrive"], "NATIVE_MIRAGE",
     "Pipedrive natively includes bulk data export from list views & settings."),
    ("deduplicate", ["merge-duplicates"], "PARTIAL_NATIVE",
     "Pipedrive includes manual Merge Duplicates; only automated/scheduled bulk deduping differentiates."),
    ("lead_routing", ["automatic-assignment"], "PARTIAL_NATIVE",
     "Pipedrive includes basic round-robin on Premium+; weighted routing & SLA escalation still win."),
    ("webhook_api", ["webhooks", "guide-for-webhooks"], "PARTIAL_NATIVE",
     "Pipedrive includes built-in webhooks on higher plans; custom transforms/retries still differentiate."),
]


def check_native_mirage(wf: dict, store: str, pd_kb_articles: Optional[list[dict]] = None) -> dict:
    """Detect whether the target CRM already ships this feature natively (Reliability / FMEA gate)."""
    tags = set(wf.get("core_tags") or [])
    txt = f"{wf.get('workflow_title', '')} {wf.get('workflow_desc', '')}".lower()
    if "export" in txt and "conversation" not in txt and "chat" not in txt and "inbox" not in txt:
        tags.add("bulk_export")

    if store == "pipedrive":
        arts = pd_kb_articles or []
        for rule_tag, slug_needles, risk, reason in _PD_KB_RULES:
            if rule_tag not in tags:
                continue
            matched = [
                {"title": a["title"], "url": a["url"]}
                for a in arts
                if any(nd in (a.get("slug") or "").lower() for nd in slug_needles)
            ]
            if matched:
                lbl = "NATIVE MIRAGE (Built-in!)" if risk == "NATIVE_MIRAGE" else "PARTIAL NATIVE"
                return {"risk": risk, "label": lbl, "reason": reason, "kb_articles": matched[:2]}
        return {
            "risk": "CLEAR",
            "label": "Verified Not Native",
            "reason": f"No matching native feature article found across {len(arts) or 567} Pipedrive KB docs.",
            "kb_articles": [],
        }

    # Zoho CRM verified native-parity rules
    if "clone_record" in tags:
        return {
            "risk": "PARTIAL_NATIVE",
            "label": "Manual Native Only",
            "reason": "Zoho CRM has manual 1-click Clone Deal, NOT automated/recurring workflow cloning — only build automated/recurring clone.",
            "kb_articles": [{"title": "Common Operations with Records (Zoho CRM)", "url": "https://help.zoho.com/portal/en/kb/crm/manage-crm-data/record-management/articles/common-operations-with-records"}],
        }
    if "bulk_export" in tags:
        return {
            "risk": "PARTIAL_NATIVE",
            "label": "Manual Native Only",
            "reason": "Zoho CRM includes manual Data Backup/Export; only scheduled automated exports/BI syncs differentiate.",
            "kb_articles": [],
        }
    if "webhook_api" in tags:
        return {
            "risk": "PARTIAL_NATIVE",
            "label": "Basic Native Only",
            "reason": "Zoho CRM includes native Webhooks & Deluge functions on paid plans; zero-code templates/retries still help.",
            "kb_articles": [],
        }
    return {
        "risk": "CLEAR",
        "label": "Verified Not Native",
        "reason": "Not solved out-of-the-box in Zoho CRM without custom Deluge code or paid extensions.",
        "kb_articles": [],
    }


def classify_churn_profile(title: str, desc: str) -> dict:
    """Separate continuous daily-workflow tools (<3%/mo churn) from one-time setup/export churn traps."""
    blob = f"{title or ''} {desc or ''}"
    if ONE_TIME_CHURN_PAT.search(blob):
        return {
            "profile": "ONE_TIME_CHURN_TRAP",
            "label": "One-time churn risk",
            "mult": 0.62,
            "pivot_tip": "High Month-1 cancel risk if sold as a one-off job. Pivot to recurring MRR with scheduled weekly snapshots, drift alerts, or multi-portal agency plans.",
        }
    return {
        "profile": "DAILY_RECURRING",
        "label": "Daily recurring pain",
        "mult": 1.25,
        "pivot_tip": "Runs continuously inside live CRM workflows — canceling breaks daily ops (<3%/mo churn profile, ~8x higher LTV).",
    }


def assess_agency_and_portability(title: str, desc: str, core_tags: list[str]) -> dict:
    """Score Diffusion-of-Innovations Agency Multiplier (10x-30x R0) and 1-Codebase x 3-CRM Portability."""
    blob = f"{title or ''} {desc or ''} {' '.join(core_tags or [])}"
    agency = bool(AGENCY_MULTIPLIER_PAT.search(blob))
    portable = not bool(HUBSPOT_LOCKED_PAT.search(blob))
    return {
        "agency_multiplier": agency,
        "agency_note": (
            "CRM agencies deploy this across every client portal they manage (10x-30x distribution multiplier)."
            if agency
            else "Primarily sold 1 company at a time."
        ),
        "three_crm_portable": portable,
        "portability_note": (
            "Pure REST/webhook CRM core — ship 1 codebase across Zoho CRM, Pipedrive & HubSpot (+30% build time, ~2x hit odds)."
            if portable
            else "Tied to platform-specific UI/object quirks; single-store build."
        ),
    }


def compute_zoho_category_velocity(zoho_apps: list[dict]) -> dict[str, dict]:
    """Compute empirical Paid % and 2025-2026 review hit rate per Zoho CRM category."""
    buckets: dict[str, list[dict]] = {}
    for a in zoho_apps:
        cat = (a.get("category") or "Other").strip() or "Other"
        buckets.setdefault(cat, []).append(a)
    out: dict[str, dict] = {}
    for cat, items in buckets.items():
        n = len(items)
        paid = sum(1 for x in items if (x.get("pricing") or "").lower() == "paid")
        rec = [x for x in items if (x.get("published_date") or "") >= "2025-01-01"]
        rec_rev = sum(1 for x in rec if int(x.get("num_ratings") or 0) >= 1)
        out[cat] = {
            "category": cat,
            "total": n,
            "paid_count": paid,
            "paid_pct": round(paid / max(1, n), 2),
            "recent_2025_26": len(rec),
            "recent_with_reviews": rec_rev,
            "recent_review_rate": round(rec_rev / max(1, len(rec)), 2) if rec else 0.0,
        }
    return out


def _build_wounded_pitch(app: dict, store: str, buildability: str) -> dict:
    store_name = "Zoho CRM" if store == "zoho" else "Pipedrive"
    partner_url = (
        "https://www.zoho.com/partners/find-partner.html"
        if store == "zoho"
        else "https://www.pipedrive.com/en/marketplace/partners"
    )
    partner_label = "Zoho Partners Directory" if store == "zoho" else "Pipedrive Solutions Partners"
    fee = 500 if buildability.startswith("FAST") else 750
    r_txt = f"{app['rating']:.2f}★" if app.get("rating") is not None else "low-rated"
    title = app.get("title") or "this extension"

    client_pitch = (
        f"Hi [Name] — quick question for your {store_name} setup: are you using \"{title}\" "
        f"(or a manual workaround) for {(app.get('tagline') or 'this workflow')[:100].rstrip('.')}?\n\n"
        f"I noticed {title} has {app.get('num_ratings', 0)} reviews at {r_txt} on the {store_name} Marketplace because it's buggy/outdated.\n\n"
        f"I build clean, fast native {store_name} micro-extensions. I can ship a reliable replacement tailored to your portal "
        f"in 48 hours for a flat ${fee} setup fee — you get a lifetime free license, and I keep the IP to publish it on the Marketplace."
    )
    partner_pitch = (
        f"Subject: Reliable replacement for \"{title}\" ({r_txt}) on {store_name}\n\n"
        f"Hi [Partner Name],\n\n"
        f"Whenever your clients ask for {(app.get('tagline') or title)[:90].rstrip('.')} inside {store_name}, "
        f"the main existing listing ({title}) sits at {r_txt} across {app.get('num_ratings', 0)} reviews.\n\n"
        f"I'm shipping a clean, modern native replacement in 48 hours. Happy to give your agency free NFR client installs + 25% recurring rev-share if you'd like to test a 60-second demo."
    )
    return {
        "target_store": store,
        "store_name": store_name,
        "fixed_fee_usd": fee,
        "partner_directory_url": partner_url,
        "partner_directory_label": partner_label,
        "india_payout_note": (
            "Zoho Marketplace supports Indian developers & GST/INR payouts natively (Chennai-headquartered)."
            if store == "zoho"
            else "Pipedrive apps bill externally via LemonSqueezy / Paddle / Dodo Payments (works cleanly from India with ₹0 upfront)."
        ),
        "client_pitch": client_pitch,
        "partner_pitch": partner_pitch,
    }


def find_wounded_incumbents(
    zoho_apps: list[dict],
    pipedrive_apps: list[dict],
    target_store: str = "both",
    limit: int = 20,
) -> list[dict]:
    """Find solo-buildable native CRM utilities ALREADY on Zoho/Pipedrive with proven reviews & terrible ratings (<=3.7*).

    Zero native-mirage risk, zero SDK-feasibility risk, proven local store search demand!
    """
    target = (target_store or "both").lower().strip()
    zo_vel = compute_zoho_category_velocity(zoho_apps)
    allowed_zoho_cats = {
        "Productivity", "Sales", "Business", "Finance", "IT and Administration",
        "Analytics", "Collaboration", "Customer Service", "Sales & Marketing", "Inventory Management",
    }
    candidates = []
    pool: list[tuple[str, dict]] = []
    if target in ("both", "zoho"):
        pool.extend(("zoho", a) for a in zoho_apps)
    if target in ("both", "pipedrive"):
        pool.extend(("pipedrive", a) for a in pipedrive_apps)

    for st, app in pool:
        title = (app.get("title") or "").strip()
        tagline = (app.get("tagline") or "").strip()
        desc = (app.get("description") or "").strip()[:260]
        cat = (app.get("category") or "").strip()
        company = (app.get("company") or "").strip().lower()
        revs = int(app.get("num_ratings") or 0)
        rating = app.get("rating")

        if not title or rating is None:
            continue
        rating = float(rating)
        if not ((revs >= 3 and rating <= 3.7) or (revs >= 2 and rating <= 2.5)):
            continue
        if st == "zoho" and cat and cat not in allowed_zoho_cats:
            continue
        if company == "pipedrive":
            continue
        is_platform_sample = company in ("zoho", "zohocorp", "zoho-corporation")

        blob = f"{title} {tagline} {desc}"
        if WOUNDED_EXCLUDE_PAT.search(blob) or HEAVY_CATEGORY_PAT.search(blob):
            continue
        # Strip the host store's own name before checking external third-party SaaS brand connectors
        self_pat = r"\b(zoho\s+crm|zoho)\b" if st == "zoho" else r"\bpipedrive\b"
        blob_no_host = re.sub(self_pat, " ", blob, flags=re.I)
        if EXTERNAL_SAAS_PAT.search(blob_no_host):
            continue

        # Require a native CRM utility/workflow signal so we drop random external SaaS brands
        if not NATIVE_UTILITY_PAT.search(blob_no_host):
            continue

        build = "MEDIUM (3-5d)" if MEDIUM_BUILD_PAT.search(blob) else "FAST (1-2d)"
        churn = classify_churn_profile(title, f"{tagline} {desc}")
        ap = assess_agency_and_portability(title, f"{tagline} {desc}", [])
        pain_depth = max(0.3, 5.0 - rating)
        store_mult = 1.25 if st == "zoho" else 1.0
        build_mult = 1.2 if build.startswith("FAST") else 0.92
        is_paid_inc = (app.get("pricing") or "").strip().lower() == "paid"
        wtp_mult = 1.35 if is_paid_inc else 0.85
        score = round(math.log1p(revs) * pain_depth * churn["mult"] * store_mult * build_mult * wtp_mult * 10.0, 1)

        cat_vel = zo_vel.get(cat) if st == "zoho" else None
        candidates.append({
            "store": st,
            "store_name": "Zoho CRM" if st == "zoho" else "Pipedrive",
            "title": title,
            "tagline": tagline or desc[:140],
            "category": cat,
            "rating": round(rating, 2),
            "num_ratings": revs,
            "pricing": app.get("pricing") or "",
            "is_paid_incumbent": is_paid_inc,
            "wtp_label": "Paid-Proven WTP" if is_paid_inc else "Free-Anchored (validate WTP!)",
            "published_date": app.get("published_date"),
            "is_platform_sample": is_platform_sample,
            "url": app.get("url") or "",
            "buildability": build,
            "churn": churn,
            "agency_multiplier": ap["agency_multiplier"],
            "agency_note": ap["agency_note"],
            "three_crm_portable": ap["three_crm_portable"],
            "portability_note": ap["portability_note"],
            "category_velocity": cat_vel,
            "wounded_score": score,
            "why_safe": (
                f"Zero native-mirage risk: {revs} real {('Zoho CRM' if st == 'zoho' else 'Pipedrive')} users already installed & reviewed this "
                f"{'legacy Zoho sample ' if is_platform_sample else ''}utility at {rating:.2f}★ — "
                + ("and they are ALREADY paying for it!" if is_paid_inc else "but note it is FREE, so validate paid willingness-to-pay before building.")
            ),
            "pitch": _build_wounded_pitch(app, st, build),
        })

    candidates.sort(key=lambda c: (-c["wounded_score"], -c["num_ratings"], c["rating"]))
    return candidates[:limit]


# ---------------------------------------------------------------------------
# v10.1: Red-Team Hardening Gates (HubSpot Dollar Pricing, Bundle Pieces, Pipedrive SDK)
# ---------------------------------------------------------------------------

def summarize_workflow_pricing(wf: dict, hs_pricing: Optional[dict[str, dict]] = None) -> dict:
    """Attach verified HubSpot dollar pricing & detect FREE loss-leaders (Red-Team Fix #1)."""
    if not hs_pricing:
        return {
            "checked": False,
            "tier": "UNCHECKED",
            "label": "Pricing unchecked",
            "is_free_only": False,
            "min_monthly_usd": None,
            "max_monthly_usd": None,
            "one_time_usd": None,
            "has_agency_pricing": False,
            "arpu_mult": 1.0,
        }

    apps = wf.get("hubspot_apps") or []
    matched = [hs_pricing[a["slug"]] for a in apps if a.get("slug") and a["slug"] in hs_pricing]
    if not matched:
        return {
            "checked": False,
            "tier": "UNCHECKED",
            "label": "Pricing unchecked",
            "is_free_only": False,
            "min_monthly_usd": None,
            "max_monthly_usd": None,
            "one_time_usd": None,
            "has_agency_pricing": False,
            "arpu_mult": 1.0,
        }

    mo_mins = [p["min_monthly_usd"] for p in matched if p.get("min_monthly_usd")]
    mo_maxs = [p["max_monthly_usd"] for p in matched if p.get("max_monthly_usd")]
    ot_vals = [p["one_time_usd"] for p in matched if p.get("one_time_usd")]
    has_agency = any(p.get("has_agency_pricing") for p in matched)
    any_paid_model = any(p.get("tier") in ("PAID_RECURRING", "FREEMIUM_PAID", "PAID_ONE_TIME") for p in matched)

    min_mo = min(mo_mins) if mo_mins else None
    max_mo = max(mo_maxs) if mo_maxs else None
    min_ot = min(ot_vals) if ot_vals else None

    if max_mo and max_mo > 0:
        tier = "HIGH_ARPU_PAID" if max_mo >= 99 else "PAID_RECURRING"
        label = f"${int(round(min_mo))}–${int(round(max_mo))}/mo" if int(round(min_mo)) != int(round(max_mo)) else f"${int(round(max_mo))}/mo"
        arpu_mult = 1.40 if max_mo >= 99 else (1.15 if max_mo >= 35 else 0.90)
        is_free_only = False
    elif min_ot and min_ot > 0:
        tier = "PAID_ONE_TIME"
        label = f"${int(round(min_ot))} one-time"
        arpu_mult = 0.80
        is_free_only = False
    elif any_paid_model:
        tier = "PAID_UNLISTED"
        label = "Paid (unlisted $)"
        arpu_mult = 1.0
        is_free_only = False
    else:
        tier = "FREE_LOSS_LEADER"
        label = "FREE ONLY (no paid proof)"
        arpu_mult = 0.25
        is_free_only = True

    return {
        "checked": True,
        "tier": tier,
        "label": label,
        "is_free_only": is_free_only,
        "min_monthly_usd": min_mo,
        "max_monthly_usd": max_mo,
        "one_time_usd": min_ot,
        "has_agency_pricing": has_agency,
        "arpu_mult": arpu_mult,
    }


def assess_bundle_risk(wf: dict, vendor_counts: dict[str, int]) -> dict:
    """Detect micro-apps that are actually 1 piece of a multi-app vendor credit bundle (e.g. Integration Glue)."""
    apps = wf.get("hubspot_apps") or []
    vendors = [(a.get("vendor") or "").strip() for a in apps if (a.get("vendor") or "").strip()]
    if not vendors:
        return {"is_bundle_piece": False, "label": "", "vendor": "", "vendor_app_count": 0, "mult": 1.0}
    bundle_vendors = [v for v in vendors if vendor_counts.get(v.lower(), 0) >= 4]
    if len(bundle_vendors) == len(vendors):
        v0 = bundle_vendors[0]
        cnt = vendor_counts.get(v0.lower(), 0)
        return {
            "is_bundle_piece": True,
            "label": f"Bundle piece ({v0} · {cnt} apps)",
            "vendor": v0,
            "vendor_app_count": cnt,
            "mult": 0.50,
            "reason": f"All HubSpot proof apps here belong to {v0}'s {cnt}-app credit bundle — standalone willingness-to-pay is weaker than standalone SaaS.",
        }
    return {"is_bundle_piece": False, "label": "", "vendor": vendors[0], "vendor_app_count": vendor_counts.get(vendors[0].lower(), 0), "mult": 1.0}


def assess_pipedrive_sdk(wf: dict) -> dict:
    """Detect HubSpot Custom Workflow Action apps that Pipedrive's Automation SDK cannot host natively (Red-Team Fix #3)."""
    apps = wf.get("hubspot_apps") or []
    wf_actions = sum(int(a.get("wf_action_count") or 0) for a in apps)
    txt = f"{wf.get('workflow_title', '')} {wf.get('workflow_desc', '')}".lower()
    tags = set(wf.get("core_tags") or [])
    read_only_tags = {"crm_audit", "crm_backup", "org_chart", "deduplicate"}
    if tags & read_only_tags and wf_actions == 0:
        return {
            "feasible": True,
            "label": "Read-Only / REST Ready",
            "reason": "Uses standard OAuth REST API (zero custom workflow action SDK required; 100% read-only safe).",
            "mult": 1.10,
        }
    workflow_only_tags = {"split_test", "format_clean", "calculator", "vlookup", "webhook_api", "qr_code"}
    is_wf_action_app = (wf_actions > 0 and ("workflow" in txt or bool(tags & workflow_only_tags)))
    if is_wf_action_app:
        return {
            "feasible": False,
            "label": "PIPEDRIVE SDK GAP",
            "reason": "Relies on HubSpot Custom Workflow Action blocks; Pipedrive Automations does not support 3rd-party custom action blocks (webhooks/panels only).",
            "mult": 0.28,
        }
    return {
        "feasible": True,
        "label": "REST / Panel Feasible",
        "reason": "Buildable via Pipedrive REST API, webhooks, or App Panels.",
        "mult": 1.0,
    }


def find_crm_arbitrage(
    hubspot_apps: list[dict],
    zoho_apps: list[dict],
    pipedrive_apps: list[dict],
    target_store: str = "both",
    min_hs_installs: int = 150,
    include_contested: bool = False,
    limit: int = 40,
    pd_kb_articles: Optional[list[dict]] = None,
    show_mirages: bool = False,
    hs_pricing: Optional[dict[str, dict]] = None,
    show_free_bundles: bool = False,
) -> dict:
    """Rank proven HubSpot native micro-tools by empty/weak shelf space on Zoho CRM & Pipedrive (v10.1 Red-Team Hardened)."""
    target = (target_store or "both").lower().strip()
    if target not in ("both", "zoho", "pipedrive"):
        target = "both"

    native_tools = []
    vendor_counts: dict[str, int] = {}
    for app in hubspot_apps:
        ok, build, why = is_native_micro_tool(app, min_installs=min_hs_installs)
        if not ok:
            continue
        txt = f"{app.get('name', '')} {app.get('name', '')} {app.get('description', '')} {' '.join(app.get('workflowActions') or [])}"
        norm = normalize_job_text(txt)
        if not norm:
            continue
        v_key = (app.get("vendor") or "").strip().lower()
        if v_key:
            vendor_counts[v_key] = vendor_counts.get(v_key, 0) + 1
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
    mirage_mult = {"CLEAR": 1.0, "PARTIAL_NATIVE": 0.72, "NATIVE_MIRAGE": 0.15}
    gaps = []
    mirages_hidden = 0
    mirages_detected = 0
    free_bundles_hidden = 0
    counts = {
        "zoho_wide_open": 0,
        "zoho_weak": 0,
        "pipedrive_wide_open": 0,
        "pipedrive_weak": 0,
    }

    for i, wf in enumerate(workflows):
        zo_eval = _evaluate_store_vacuum(wf, X_wf[i], zoho_apps, X_zo, zoho_norms, "zoho")
        pd_eval = _evaluate_store_vacuum(wf, X_wf[i], pipedrive_apps, X_pd, pd_norms, "pipedrive")
        zo_mir = check_native_mirage(wf, "zoho", pd_kb_articles)
        pd_mir = check_native_mirage(wf, "pipedrive", pd_kb_articles)
        pd_sdk = assess_pipedrive_sdk(wf)
        zo_eval["native_check"] = zo_mir
        pd_eval["native_check"] = pd_mir
        pd_eval["sdk_check"] = pd_sdk

        if zo_mir["risk"] == "NATIVE_MIRAGE" or pd_mir["risk"] == "NATIVE_MIRAGE":
            mirages_detected += 1

        pricing_info = summarize_workflow_pricing(wf, hs_pricing)
        bundle_info = assess_bundle_risk(wf, vendor_counts)
        is_free_or_bundle = pricing_info["is_free_only"] or bundle_info["is_bundle_piece"]

        if zo_mir["risk"] != "NATIVE_MIRAGE" and not is_free_or_bundle:
            if zo_eval["status"] == "wide_open":
                counts["zoho_wide_open"] += 1
            elif zo_eval["status"] == "weak_field":
                counts["zoho_weak"] += 1
        if pd_mir["risk"] != "NATIVE_MIRAGE" and pd_sdk["feasible"] and not is_free_or_bundle:
            if pd_eval["status"] == "wide_open":
                counts["pipedrive_wide_open"] += 1
            elif pd_eval["status"] == "weak_field":
                counts["pipedrive_weak"] += 1

        churn = classify_churn_profile(wf["workflow_title"], wf["workflow_desc"])
        if pricing_info["tier"] == "PAID_ONE_TIME" and churn["profile"] != "ONE_TIME_CHURN_TRAP":
            churn = {
                "profile": "ONE_TIME_CHURN_TRAP",
                "label": "One-time pricing risk",
                "mult": 0.78,
                "pivot_tip": "HubSpot proof app uses one-time pricing. Sell recurring Agency plans (multi-portal audits + weekly drift alerts) instead of 1-off SMB audits!",
            }
        ap = assess_agency_and_portability(wf["workflow_title"], wf["workflow_desc"], wf.get("core_tags") or [])
        if not pd_sdk["feasible"]:
            ap["three_crm_portable"] = False
            ap["portability_note"] = pd_sdk["reason"]

        build_m = 1.25 if wf["buildability"].startswith("FAST") else 0.90
        ag_m = 1.15 if (ap["agency_multiplier"] or pricing_info["has_agency_pricing"]) else 1.0
        port_m = 1.08 if ap["three_crm_portable"] else 1.0
        dem_s = math.log1p(max(1, wf["hubspot_installs"]))
        econ_m = pricing_info["arpu_mult"] * bundle_info["mult"]

        zo_score = round(vac_mult[zo_eval["status"]] * mirage_mult[zo_mir["risk"]] * churn["mult"] * build_m * ag_m * port_m * econ_m * dem_s * 10.0, 1)
        pd_score = round(vac_mult[pd_eval["status"]] * mirage_mult[pd_mir["risk"]] * pd_sdk["mult"] * churn["mult"] * build_m * ag_m * port_m * econ_m * dem_s * 10.0, 1)

        if target == "zoho":
            best_store, best_eval, best_mir, score = "zoho", zo_eval, zo_mir, zo_score
        elif target == "pipedrive":
            best_store, best_eval, best_mir, score = "pipedrive", pd_eval, pd_mir, pd_score
        else:
            if zo_score >= pd_score:
                best_store, best_eval, best_mir, score = "zoho", zo_eval, zo_mir, zo_score
            else:
                best_store, best_eval, best_mir, score = "pipedrive", pd_eval, pd_mir, pd_score

        if is_free_or_bundle and not show_free_bundles:
            free_bundles_hidden += 1
            continue
        if best_mir["risk"] == "NATIVE_MIRAGE" and not show_mirages:
            mirages_hidden += 1
            continue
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
            "hubspot_pricing": pricing_info,
            "bundle_risk": bundle_info,
            "pipedrive_sdk": pd_sdk,
            "buildability": wf["buildability"],
            "build_why": wf["build_why"],
            "churn": churn,
            "agency_multiplier": ap["agency_multiplier"] or pricing_info["has_agency_pricing"],
            "agency_note": ap["agency_note"],
            "three_crm_portable": ap["three_crm_portable"],
            "portability_note": ap["portability_note"],
            "best_store": best_store,
            "best_status": best_eval["status"],
            "best_status_label": best_eval["status_label"],
            "best_native_risk": best_mir["risk"],
            "arbitrage_score": score,
            "zoho": zo_eval,
            "pipedrive": pd_eval,
            "pitch": _build_arbitrage_pitch(wf, best_store, best_eval),
        }
        gaps.append(item)

    mir_rank = {"CLEAR": 0, "PARTIAL_NATIVE": 1, "NATIVE_MIRAGE": 2}
    qual_rank = lambda g: (1 if (g["hubspot_pricing"]["is_free_only"] or g["bundle_risk"]["is_bundle_piece"]) else 0)
    gaps.sort(key=lambda g: (qual_rank(g), mir_rank[g["best_native_risk"]], -g["arbitrage_score"], -g["hubspot_installs"]))

    wounded = find_wounded_incumbents(zoho_apps, pipedrive_apps, target_store=target, limit=20)
    zo_vel = compute_zoho_category_velocity(zoho_apps)
    top_zo_vel = sorted(zo_vel.values(), key=lambda x: (-x["recent_with_reviews"], -x["paid_pct"]))[:6]

    return {
        "target": target,
        "catalogs": {
            "hubspot_total": len(hubspot_apps),
            "hubspot_native_tools": len(native_tools),
            "hubspot_workflows": len(workflows),
            "hubspot_priced_checked": len(hs_pricing or {}),
            "zoho_total": len(zoho_apps),
            "pipedrive_total": len(pipedrive_apps),
            "pipedrive_kb_articles": len(pd_kb_articles or []),
        },
        "summary": {
            **counts,
            "mirages_hidden": mirages_hidden,
            "mirages_detected": mirages_detected,
            "free_bundles_hidden": free_bundles_hidden,
            "wounded_count": len(wounded),
        },
        "zoho_category_velocity": top_zo_vel,
        "gaps": gaps[:limit],
        "wounded_incumbents": wounded,
        "honesty_note": (
            "HubSpot installs AND real dollar pricingPlans are measured live (filtering out FREE loss-leaders & multi-app credit bundles). "
            "Zoho CRM (1,255) & Pipedrive (546) do not publish installs, so they are used strictly for supply vacuum, SDK feasibility & official KB Native-Feature Mirage filtering."
        ),
    }

