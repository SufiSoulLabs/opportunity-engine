"""Offline unit tests for the deterministic core (no network)."""
from datetime import datetime, timedelta, timezone

import pytest

from app import config, ev, metrics
from app.models import Listing, Niche
from app.router import UnsupportedURL, route

NOW = datetime.now(timezone.utc)


def wp(id, installs, rating, n, days_ago, r12=(0, 0), author=None):
    return Listing("wordpress", id, id, id, f"https://wordpress.org/plugins/{id}/", author or f"author_{id}", installs, rating, n,
                   last_updated=NOW - timedelta(days=days_ago), added=NOW - timedelta(days=2000),
                   extra={"ratings": {"1": r12[0], "2": r12[1], "5": n}, "support_threads": 20,
                          "support_threads_resolved": 10})


def test_router():
    assert route("wordpress.org/plugins/").platform == "wordpress"
    t = route("https://wordpress.org/plugins/tags/woocommerce/")
    assert (t.mode, t.value) == ("tag", "woocommerce")
    t = route("https://apify.com/store/categories/lead-generation")
    assert (t.platform, t.mode, t.value) == ("apify", "category", "LEAD_GENERATION")
    assert route("apify.com/store", focus="linkedin").mode == "search"
    with pytest.raises(UnsupportedURL):
        route("https://www.etsy.com")


def test_classification():
    assert metrics.classify_listing(wp("q", 1e5, 4.8, 200, 10)) == "quality"
    assert metrics.classify_listing(wp("a", 1e5, 4.8, 200, 500)) == "abandoned"
    assert metrics.classify_listing(wp("w", 1e5, 3.0, 200, 10)) == "weak"
    assert metrics.classify_listing(wp("u", 1e5, 5.0, 2, 10)) == "unproven"


def _niche(listings, nid=0):
    n = Niche(nid, f"n{nid}", ["x"], listings)
    metrics.measure(n, "wordpress")
    metrics.apply_gates(n, "wordpress")
    return n


def test_saturated_niche_is_flagged_not_killed():
    n = _niche([wp(f"q{i}", 1e6, 4.8, 500, 5) for i in range(4)])
    assert n.passed and n.metrics["saturated"]
    assert any("Crowded:" in f for f in n.flags)


def _cohort(n, entrants, successes, winners=(), rate=0.05):
    n.metrics["cohort"] = {"entrants": entrants, "successes": successes, "expected": entrants * rate,
                           "winner_demands": list(winners), "winners": [], "old_entrants": 0, "old_successes": 0}
    return n


PLAT = {"p_ref": 0.05, "k": 4, "winner_demands": [2_000, 5_000, 20_000, 100_000]}


def test_abandoned_leader_is_displaceable_and_ranks_above_saturated():
    open_niche = _niche([wp("old", 5e5, 4.5, 300, 900), wp("meh", 1e5, 3.2, 80, 30), wp("tiny", 3e4, 5, 3, 10)], 1)
    assert open_niche.passed
    assert open_niche.metrics["underserved_share"] > 0.8
    sat = _niche([wp(f"q{i}", 2e5, 4.9, 500, 5) for i in range(3)] + [wp("x", 1e4, 3.0, 50, 5)], 2)
    for n in (open_niche, sat):
        _cohort(n, 10, 1)
    ev.simulate([open_niche, sat], "wordpress", PLAT)
    assert open_niche.ev["rank"] == 1


def test_measured_odds_drive_ranking_not_size():
    # Same structure; the SMALLER niche has a far better entrant record and must rank first
    big = _cohort(_niche([wp("a1", 1e6, 3.0, 100, 400), wp("a2", 2e5, 3.1, 100, 400), wp("a3", 1e5, 3.5, 100, 30)], 1), 30, 0)
    small = _cohort(_niche([wp("b1", 1e5, 3.0, 100, 400), wp("b2", 2e4, 3.1, 100, 400), wp("b3", 1e4, 3.5, 100, 30)], 2), 30, 12)
    ev.simulate([big, small], "wordpress", PLAT)
    assert small.ev["odds_p50"] > 3 * big.ev["odds_p50"]  # shrinkage (k=4) caps the gap
    assert small.ev["rank"] == 1
    e = small.ev
    assert e["mrr_p10"] < e["mrr_p25"] < e["mrr_p50"] < e["mrr_p90"]


def test_payoff_capped_by_displaceable_demand():
    n = _cohort(_niche([wp("q", 9e4, 4.9, 400, 5), wp("w", 2e3, 3.0, 50, 5), wp("u", 1e3, 5, 2, 5)], 1), 5, 1)
    disp = n.metrics["displaceable_demand"]
    ev.simulate([n], "wordpress", {"p_ref": 0.05, "k": 4, "winner_demands": [5e6] * 10})
    cap = max(disp, config.TRACTION["wordpress"])
    lo, mid, hi = config.DEMAND_MEASUREMENT_SPREAD["wordpress"]
    assert n.ev["if_works_units_p50"] < cap * hi * 2.5  # pooled 5M winners can't leak through the cap


def test_shrinkage_small_samples_not_closed_large_samples_closed():
    tiny = _cohort(_niche([wp("old", 5e5, 4.5, 300, 900), wp("meh", 1e5, 3.2, 80, 30), wp("t", 3e4, 5, 3, 10)], 1), 2, 0)
    metrics.apply_cohort_gates(tiny, "wordpress", platform_median_demand=1e9)
    assert tiny.passed
    assert any(f.startswith("Untested") for f in tiny.flags)
    # 40 entrants x 1.6% = 0.64 expected successes: zero is NOT evidence of a closed niche
    meh = _cohort(_niche([wp("old3", 5e5, 4.5, 300, 900), wp("meh3", 1e5, 3.2, 80, 30), wp("t3", 3e4, 5, 3, 10)], 3), 40, 0, rate=0.016)
    metrics.apply_cohort_gates(meh, "wordpress", platform_median_demand=1e9)
    assert meh.passed
    big = _cohort(_niche([wp("old2", 5e5, 4.5, 300, 900), wp("meh2", 1e5, 3.2, 80, 30), wp("t2", 3e4, 5, 3, 10)], 2), 300, 0, rate=0.016)
    metrics.apply_cohort_gates(big, "wordpress", platform_median_demand=1e9)
    assert any(g.startswith("Closed") for g in big.gates_failed)


def test_white_space_passes_with_downgraded_confidence():
    n = _cohort(_niche([wp("old", 5e5, 4.5, 300, 900), wp("meh", 1e5, 3.2, 80, 30), wp("t", 3e4, 5, 3, 10)], 1), 1, 0)
    before = n.metrics["confidence"]
    metrics.apply_cohort_gates(n, "wordpress", platform_median_demand=1)
    assert n.passed and n.flags[0].startswith("White space")
    assert n.metrics["confidence"] == {"HIGH": "MEDIUM", "MEDIUM": "LOW", "LOW": "LOW"}[before]


def test_builder_blocker_gate():
    n = Niche(0, "payment gateway", ["payment gateway", "checkout"],
              [wp("pg-a", 5e5, 3.0, 300, 900), wp("pg-b", 1e5, 3.2, 80, 30), wp("pg-c", 3e4, 5, 3, 10)])
    metrics.measure(n, "wordpress")
    metrics.apply_gates(n, "wordpress")
    assert any("partnerships" in g for g in n.gates_failed)


def test_first_party_leader_gate():
    def l(id, title, author, inst):
        x = wp(id, inst, 4.0, 100, 10)
        x.title, x.author = title, author
        return x
    ls = [l("mc", "Mailchimp for WordPress", "Mailchimp", 2e6)] + \
         [l(f"o{i}", f"Mailchimp addon {i}", "indie", 2e4) for i in range(4)]
    n = Niche(0, "mailchimp", ["mailchimp"], ls)
    metrics.measure(n, "wordpress")
    metrics.apply_gates(n, "wordpress")
    assert any("first-party" in g for g in n.gates_failed)
    # An indie vendor whose brand is only in its own title is NOT first-party
    ls2 = [l("wpf", "WPForms Lite", "WPForms", 2e6)] + [l(f"f{i}", f"Contact form {i}", "indie", 2e4) for i in range(4)]
    n2 = Niche(1, "forms", ["forms"], ls2)
    metrics.measure(n2, "wordpress")
    metrics.apply_gates(n2, "wordpress")
    assert not n2.metrics["leader_first_party"]


def test_niche_model_assigns_listing_to_own_niche():
    from app.niches import build_niches
    topics = {"seo": "seo meta sitemap schema search ranking", "forms": "contact form builder fields submit email",
              "backup": "backup restore database cloud migration", "gallery": "image gallery lightbox photo slider"}
    ls = []
    for t, words in topics.items():
        for i in range(8):
            ls.append(Listing("wordpress", f"{t}{i}", f"{t} {i}", f"{words} {t} variant{i % 3}",
                              "u", "a", 1000, 4.5, 10))
    niches, model = build_niches(ls, "wordpress")
    own = {l.id: n.id for n in niches for l in n.listings}
    probe = ls[::5]
    got = model.assign(probe)
    assert sum(g == own[l.id] for g, l in zip(got, probe)) >= 0.8 * len(probe)


def test_backtest_detects_signal_on_synthetic_data():
    from app import cohorts
    import random
    rng = random.Random(1)
    ns = []
    for i, mult in enumerate([0.3, 0.6, 2.5, 4.0] * 3):
        n = Niche(i, f"n{i}", [], [])
        base = 0.05
        recent = [(base, int(rng.random() < base * mult)) for _ in range(80)]
        n.metrics["cohort"] = {"old_expected": 4.0, "old_successes": round(4.0 * mult), "_recent": recent}
        ns.append(n)
    bt = cohorts.backtest(ns)
    assert bt["status"] == "ok" and bt["brier_skill"] > 0 and bt["auc"] > 0.65
    # Pure noise: no k should help much, and the age-only AUC is uninformative
    for n in ns:
        n.metrics["cohort"]["old_successes"] = rng.choice([0, 4, 8])
    bt2 = cohorts.backtest(ns)
    assert bt2["brier_skill"] < bt["brier_skill"]


def test_platform_risk_word_boundaries():
    n = Niche(0, "email", ["email", "maintenance"], [wp("email-plugin", 1e5, 4, 20, 5)])
    level, _ = metrics.platform_risk(n, "wordpress")
    assert level == "LOW"  # "ai" must not match inside "email"/"maintenance"
    n2 = Niche(0, "sitemap", ["xml sitemap"], [wp("s", 1e5, 4, 20, 5)])
    assert metrics.platform_risk(n2, "wordpress")[0] == "HIGH"


# ---------------------------------------------------------------------------
# v3: data robustness, honest backtest, owner hazard + regime break, test loop
# ---------------------------------------------------------------------------
def test_apify_missing_usage_is_unknown_not_zero():
    from app.adapters import apify
    full = apify._to_listing({"id": "a", "title": "t", "stats": {"totalUsers30Days": 40}})
    imp = apify._to_listing({"id": "b", "title": "t", "stats": {"totalUsers7Days": 7}})
    miss = apify._to_listing({"id": "c", "title": "t", "stats": {}})
    assert full.demand == 40 and full.extra["demand_source"] == "measured"
    assert imp.demand == pytest.approx(30) and imp.extra["demand_source"] == "imputed"
    assert miss.demand != miss.demand and miss.extra["demand_source"] == "missing"   # NaN, never 0


def _bt_niches(mults, old_fn, seed=1, n_ent=120):
    import random
    rng = random.Random(seed)
    ns = []
    for i, mult in enumerate(mults):
        n = Niche(i, f"n{i}", [], [])
        recent = [(0.05, int(rng.random() < 0.05 * mult)) for _ in range(n_ent)]
        n.metrics["cohort"] = {"old_expected": 4.0, "old_successes": old_fn(rng, mult), "_recent": recent}
        ns.append(n)
    return ns


def test_backtest_ci_says_no_skill_on_noise_and_skill_on_signal():
    from app import cohorts
    mults = [0.3, 0.6, 2.5, 4.0] * 4
    sig = cohorts.backtest(_bt_niches(mults, lambda r, m: round(4.0 * m)))
    assert sig["status"] == "ok" and sig["skill"] and sig["skill_ci"][0] > 0
    assert sig["configs_tried"] == len(config.PRIOR_GRID)
    noise = cohorts.backtest(_bt_niches([1.0] * 16, lambda r, m: r.choice([0, 4, 8, 12]), seed=3))
    assert noise["status"] == "ok" and not noise["skill"] and noise["skill_ci"][0] <= 0
    assert "no measurable niche skill" in noise["verdict"]


def _apify_listing(i, cats, demand=500):
    return Listing("apify", f"a{i}", f"actor {i}", f"actor {i}", f"https://apify.com/x/a{i}", f"dev{i}", demand,
                   4.6, 5, last_updated=NOW - timedelta(days=10), added=NOW - timedelta(days=400),
                   extra={"categories": cats, "notice": "NONE", "users7": 100, "users30": demand,
                          "users90": demand * 3, "users_total": demand * 5, "pricing": {"model": "FREE"}})


def test_apify_crowded_area_is_gated_by_regime_break():
    crowded = Niche(0, "ig", ["instagram"], [_apify_listing(i, ["INSTAGRAM", "SOCIAL_MEDIA"]) for i in range(4)]
                    + [_apify_listing(9, ["REAL_ESTATE"])])
    niche_ok = Niche(1, "jobs", ["jobs"], [_apify_listing(i, ["JOB_LISTINGS"]) for i in range(5)])
    for n in (crowded, niche_ok):
        metrics.measure(n, "apify")
        metrics.apply_gates(n, "apify")
    assert any(g.startswith("Rules changed") for g in crowded.gates_failed)
    assert crowded.metrics["regime"]["share"] == pytest.approx(0.8)
    assert not any(g.startswith("Rules changed") for g in niche_ok.gates_failed)


def test_owner_entry_flags_and_cuts_durability():
    def mk(nid, owner_recent):
        n = _niche([wp(f"x{nid}{i}", 5e4, 3.5, 30, 20) for i in range(4)], nid)
        _cohort(n, 40, 3, winners=[5_000, 8_000, 12_000])
        n.metrics["cohort"]["owner_recent"] = owner_recent
        metrics.apply_cohort_gates(n, "wordpress", 1e9)
        return n
    hit = mk(1, [{"title": "Official thing", "url": "u", "added": "2026-01-01"}])
    clean = mk(2, [])
    assert hit.metrics["owner_hazard"] and hit.flags[0].startswith("Platform owner entered recently")
    assert not clean.metrics["owner_hazard"]
    ev.simulate([hit, clean], "wordpress", PLAT)
    assert hit.ev["if_works_mrr_p50"] < clean.ev["if_works_mrr_p50"]


def test_bayes_update_direction():
    from app import calibration
    p = 0.05
    assert calibration.bayes(p, True) > p > calibration.bayes(p, False)
    # an uninformative test (equal likelihoods) changes nothing
    assert calibration.bayes(p, True, 0.5, 0.5) == pytest.approx(p)


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    from app import store
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "t.db"))
    return store


def _run_with(store, run_id="r1"):
    ranked = [{"label": "forms · contact", "keywords": ["contact form", "forms"], "ev": {"odds_p50": 0.04, "rank": 1,
               "if_works_mrr_p50": 300}, "playbook": {"wedge": "w"}, "metrics": {"underserved_share": 0.4}},
              {"label": "form builder · surveys", "keywords": ["form builder", "surveys"], "ev": {"odds_p50": 0.03,
               "rank": 2, "if_works_mrr_p50": 200}},
              {"label": "backup · migration", "keywords": ["backup"], "ev": {"odds_p50": 0.02, "rank": 3,
               "if_works_mrr_p50": 100}}]
    store.save_run(run_id, "u", "wordpress", "WP", 10, {"platform": "wordpress", "ranked": ranked})


def test_preregistered_card_verdict_lock_and_pivots(tmp_db):
    from app import calibration
    store = tmp_db
    _run_with(store)
    card = {"run_id": "r1", "platform": "wordpress", "niche_label": "forms · contact",
            "niche_keywords": ["contact form", "forms"], "p_engine": 0.04, "theory": "t", "hypothesis": "h",
            "metric": "pre-orders", "threshold": 3, "deadline": "2026-12-13"}
    tid = store.create_test(card)
    assert store.get_test(tid)["intact"]
    with pytest.raises(ValueError):
        store.set_traction(tid, True)                 # can't follow up an open test
    t = store.close_test(tid, 2, "close but no")
    assert t["status"] == "kill"                      # verdict from the locked threshold
    with pytest.raises(ValueError):
        store.close_test(tid, 10, "retry")            # no rewriting results
    s = calibration.summary("wordpress")
    row = s["tests"][0]
    assert row["niche_posterior"]["posterior"] < 0.04
    assert [p["label"] for p in row["pivots"]] == ["form builder · surveys"]   # adjacent, gated survivors only
    with store.conn() as c:                           # tampering with a locked field is detectable
        c.execute("UPDATE tests SET threshold=1 WHERE id=?", (tid,))
    assert not store.get_test(tid)["intact"]


def test_personal_calibration_needs_enough_followups():
    from app import calibration
    tests = [{"status": "pass", "traction": 0, "p_engine": 0.05} for _ in range(3)]
    cal = calibration.personal_multiplier(tests)
    assert not cal["active"] and cal["multiplier"] == 1.0
    tests = [{"status": "pass", "traction": 0, "p_engine": 0.2} for _ in range(10)]
    cal = calibration.personal_multiplier(tests)
    assert cal["active"] and cal["multiplier"] < 1.0


def test_tests_api_round_trip(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    _run_with(tmp_db)
    cl = TestClient(app)
    d = cl.get("/api/tests/draft", params={"run_id": "r1", "label": "forms · contact"}).json()
    assert d["threshold"] == config.KILL_METRIC["wordpress"][1] and d["p_engine"] == 0.04
    body = {k: d[k] for k in ("theory", "hypothesis", "metric", "threshold", "deadline")}
    t = cl.post("/api/tests", json={"run_id": "r1", "niche_label": "forms · contact", **body}).json()
    assert t["p_engine"] == 0.04                      # prior comes from the stored run, not the client
    r = cl.post(f"/api/tests/{t['id']}/result", json={"value": d["threshold"] + 2}).json()
    assert r["status"] == "pass" and r["niche_posterior"]["posterior"] > 0.04
    assert cl.post(f"/api/tests/{t['id']}/result", json={"value": 0}).status_code == 409
    assert cl.post(f"/api/tests/{t['id']}/traction", json={"reached": True}).status_code == 200


# ---------------------------------------------------------------------------
# v4: Pandora's box (R1), owner effect (R2), Murphy (R3), Wayback & T1/T6
# ---------------------------------------------------------------------------
def test_pandora_reservation_value_closed_form():
    import numpy as np
    w = np.linspace(0.0, 1.0, 100_001)
    for c in (0.02, 0.08, 0.25):
        z = ev.reservation_value(w, c)
        assert z == pytest.approx(1.0 - (2 * c) ** 0.5, abs=1e-3)
    # Same mean (200), but wider upside beats narrow safe bet when search costs 50
    safe = ev.reservation_value(np.full(1000, 2000.0), 50.0, np.full(1000, 0.10))
    upside = ev.reservation_value(np.full(1000, 10000.0), 50.0, np.full(1000, 0.02))
    assert upside > safe
    # Below cost: negative reservation value (not worth opening)
    assert ev.reservation_value(np.full(100, 10.0), 50.0) < 0


def test_murphy_decomposition_identity():
    import numpy as np
    from app import cohorts
    p = np.array([0.1] * 100 + [0.9] * 100)
    y = np.array([1] * 10 + [0] * 90 + [1] * 90 + [0] * 10, dtype=float)
    m = cohorts.murphy_decomposition(p, y)
    assert m["reliability"] == pytest.approx(0.0, abs=1e-9)
    assert m["reliability"] - m["resolution"] + m["uncertainty"] == pytest.approx(m["brier_binned"], abs=1e-9)
    assert m["resolution"] > 0.1


def test_owner_effect_controls_durability_cut():
    def mk(nid, owner_recent):
        n = _niche([wp(f"z{nid}{i}", 5e4, 3.5, 30, 20) for i in range(4)], nid)
        _cohort(n, 40, 3, winners=[5_000, 8_000, 12_000])
        n.metrics["cohort"]["owner_recent"] = owner_recent
        metrics.apply_cohort_gates(n, "wordpress", 1e9)
        return n
    a, b = mk(1, [{"title": "Official", "url": "u", "added": "2026-01-01"}]), mk(2, [])
    ev.simulate([a, b], "wordpress", {**PLAT, "owner_effect": {"hurts": False}})
    assert not a.ev["owner_cut_applied"]
    assert a.ev["if_works_mrr_p50"] == pytest.approx(b.ev["if_works_mrr_p50"], rel=0.15)
    assert a.ev["exit_value_p50"] > a.ev["if_works_mrr_p50"] * 12   # Acquire.com ~3.9x annual profit
    a2, b2 = mk(1, [{"title": "Official", "url": "u", "added": "2026-01-01"}]), mk(2, [])
    ev.simulate([a2, b2], "wordpress", {**PLAT, "owner_effect": {"hurts": True}})
    assert a2.ev["owner_cut_applied"] and a2.ev["if_works_mrr_p50"] < b2.ev["if_works_mrr_p50"]


def test_wayback_parsers():
    from app import timetravel
    assert timetravel.parse_installs("1+ million") == 1_000_000
    assert timetravel.parse_installs("100,000+ active installations") == 100_000
    assert timetravel.parse_installs("Fewer than 10") == 5.0
    ts = datetime(2024, 11, 15, tzinfo=timezone.utc)
    page_html = ('Active installations <strong>50,000+</strong> "ratingValue": 4.6, "ratingCount": 120, '
                 '"dateModified": "2024-10-01T00:00:00+00:00" class="counter-count">12 of 20')
    p = timetravel.parse_page(page_html, ts)
    assert p["installs"] == 50_000 and p["rating"] == 4.6 and p["num_ratings"] == 120 and p["support_threads"] == 20
    browse_html = ('<li class="wp-block-post plugin_tags-seo plugin_tags-sitemap">'
                   '<h3 class="entry-title"><a href="https://wordpress.org/plugins/demo-seo/">Demo SEO</a></h3>'
                   '<div data-rating="4.8"></div><span class="rating-count">(88 total ratings)</span>'
                   '<div class="entry-excerpt">Fast SEO</div>'
                   '<span class="plugin-author"><span>Jane</span></span>'
                   '<span class="active-installs"><span>20,000+ active installations</span></span>'
                   '<span class="tested-with"><span>Tested with 6.6.2</span></span></li>')
    cards = timetravel.parse_browse_page(browse_html, ts)
    assert len(cards) == 1 and cards[0]["slug"] == "demo-seo" and cards[0]["installs"] == 20_000 and cards[0]["tags"] == ["seo", "sitemap"]


def test_synthetic_known_answer_recovers_truth():
    from app import validate
    res = validate.test_synthetic()
    assert res["passed"] and res["spearman"] >= config.VALIDATION["synthetic_min_spearman"] and res["detected_skill"]


def test_forecast_ledger_lock_and_tamper(tmp_db):
    store = tmp_db
    ranked = [{"label": "seo · sitemap", "keywords": ["seo"],
               "ev": {"rank": 1, "test_next_rank": 1, "odds_p50": 0.03, "mrr_p25": 10.0, "if_works_mrr_p50": 300.0}}]
    assert store.save_forecast("run1", "wordpress", "https://wordpress.org/plugins/", ranked)
    assert not store.save_forecast("run2", "wordpress", "https://wordpress.org/plugins/", ranked)  # monthly dedupe
    fs = store.list_forecasts("wordpress")
    assert len(fs) == 1 and fs[0]["intact"] and fs[0]["status"] == "maturing"
    with store.conn() as c:
        c.execute("UPDATE forecasts SET due_6m='2099-01-01' WHERE id=?", (fs[0]["id"],))
    assert not store.list_forecasts("wordpress")[0]["intact"]


# ---------------------------------------------------------------------------
# v5: Atlassian Cloud Marketplace adapter, real pricing, Connect EOL flag
# ---------------------------------------------------------------------------
def test_atlassian_routing_and_pricing_parser():
    from app.adapters import atlassian
    t1 = route("https://marketplace.atlassian.com/")
    t2 = route("https://marketplace.atlassian.com/?product=jira")
    t3 = route("https://marketplace.atlassian.com/?query=gantt")
    assert (t1.platform, t1.mode) == ("atlassian", "all")
    assert (t2.platform, t2.mode, t2.value) == ("atlassian", "product", "jira")
    assert (t3.platform, t3.mode, t3.value) == ("atlassian", "search", "gantt")

    pr = {"items": [
        {"unitCount": 10, "amount": 0.0, "monthsValid": 1},
        {"unitCount": 25, "amount": 600.0, "monthsValid": 12},
    ]}
    assert atlassian.parse_monthly_price_for_team(pr, 25) == pytest.approx(50.0)
    pr_unit = {"items": [], "perUnit": {"items": [{"amount": 2.0, "monthsValid": 1}]}}
    assert atlassian.parse_monthly_price_for_team(pr_unit, 25) == pytest.approx(50.0)


def test_atlassian_connect_eol_is_weak_and_measured_price_drives_ev():
    def atl(i, demand, connect=False):
        return Listing("atlassian", f"k{i}", f"App {i}", f"workflow app {i}", f"https://marketplace.atlassian.com/apps/{i}",
                       f"Vendor{i}", demand, 4.7, 50, last_updated=NOW - timedelta(days=20),
                       added=NOW - timedelta(days=400), extra={"connect": connect, "payment": "atlassian"})

    n_hi = Niche(0, "enterprise", ["enterprise"], [atl(i, 500, connect=(i < 2)) for i in range(4)])
    n_lo = Niche(1, "cheap", ["cheap"], [atl(i + 10, 500, connect=False) for i in range(4)])
    for n in (n_hi, n_lo):
        metrics.measure(n, "atlassian")
        metrics.apply_gates(n, "atlassian")
        _cohort(n, 20, 2, winners=[200, 300, 500])
    assert n_hi.metrics["connect_share"] == pytest.approx(0.5)
    assert any("Legacy Connect" in f for f in n_hi.flags)
    from app import reviews
    assert any("legacy Connect EOL" in g for g in reviews.structural_gaps(n_hi, "atlassian"))
    # Old Atlassian apps (>3y) should NOT show 100% new_entrant_share
    old_atl = Niche(2, "old", ["old"], [Listing("atlassian", f"o{i}", f"Old {i}", f"old {i}", "u", f"v{i}", 500, 4.7, 50,
                    last_updated=NOW - timedelta(days=20), added=NOW - timedelta(days=1500), extra={"connect": False}) for i in range(4)])
    metrics.measure(old_atl, "atlassian")
    assert old_atl.metrics["new_entrant_share"] == pytest.approx(0.0)
    n_hi.metrics["measured_price_25u"] = 200.0
    n_lo.metrics["measured_price_25u"] = 20.0
    ev.simulate([n_hi, n_lo], "atlassian", {"p_ref": 0.1, "k": 4, "winner_demands": [200, 400], "owner_effect": {"hurts": False}})
    assert n_hi.ev["price_measured"] and n_hi.ev["if_works_mrr_p50"] > n_lo.ev["if_works_mrr_p50"] * 4


# ---------------------------------------------------------------------------
# v5.1: Empirical playbook upgrades
# ---------------------------------------------------------------------------
def test_cluster_dedupe_and_assign_remap():
    from app import niches
    # Build two nearly identical "qa testing" sub-groups plus 8 distinct other topics
    ls = []
    for i in range(12):
        ls.append(Listing("atlassian", f"qa{i}", f"QA Test Management Suite {i}",
                          f"qa test testing execution cases plans {i}", "u", f"v{i}", 500, 4.5, 20))
    for g, kw in enumerate(["timesheet worklog billing", "gantt roadmap timeline", "calendar schedule events",
                            "backup restore snapshot", "diagram flowchart bpmn", "poker sprint estimation",
                            "pdf word export", "crm leads pipeline"]):
        for j in range(5):
            ls.append(Listing("atlassian", f"g{g}_{j}", f"{kw} {j}", f"{kw} {kw} {j}", "u", f"v{g}_{j}", 400, 4.5, 10))
    ns, model = niches.build_niches(ls, "atlassian", seed=0)
    labels = [n.label for n in ns]
    assert len(labels) == len(set(labels)), f"Duplicate niche labels remain: {labels}"
    out = model.assign([Listing("atlassian", "new_qa", "QA Test Cases", "qa test testing execution cases", "u", "vx", 10, None, 0)])
    assert out[0] is None or out[0] in {n.id for n in ns}


def test_min_publishers_gate_and_structural_lanes():
    # Single-author spam cluster -> killed by independent_publishers < 3
    spam = Niche(0, "spam", ["spam"], [wp(f"s{i}", 20_000, 3.5, 20, 30, author="one_vendor") for i in range(4)])
    metrics.measure(spam, "wordpress")
    metrics.apply_gates(spam, "wordpress")
    assert any("independent publishers" in g for g in spam.gates_failed)

    # Monopoly + look-alike clones + 0% Page-1 newcomers -> Caution lane, never Safe Entry
    clones = [Listing("wordpress", f"c{i}", "Super Contact Form Builder Pro", "contact form", "u", f"dev{i}",
                      100_000 if i == 0 else 1_000, 3.5, 20, last_updated=NOW - timedelta(days=30),
                      added=NOW - timedelta(days=1200)) for i in range(6)]
    n_caut = Niche(1, "forms", ["forms"], clones)
    metrics.measure(n_caut, "wordpress")
    metrics.apply_gates(n_caut, "wordpress")
    n_caut.metrics["cohort"] = {"entrants": 12, "successes": 2, "obs": 2.0, "expected": 1.5}
    assert n_caut.metrics["monopoly_lockin"]
    assert n_caut.metrics["clone_density"] >= 0.55
    assert n_caut.metrics["page1_newcomer_share_24m"] == 0.0
    assert metrics.assign_lane(n_caut) == "caution"

    # Tiny cohort -> Early-Wave Watchlist
    n_ew = Niche(2, "tiny", ["tiny"], [wp(f"t{i}", 10_000, 3.5, 20, 30) for i in range(5)])
    metrics.measure(n_ew, "wordpress")
    n_ew.metrics["cohort"] = {"entrants": 2, "successes": 1, "obs": 1.0, "expected": 0.2}
    assert metrics.assign_lane(n_ew) == "early_wave"

    # Clean niche with diverse publishers, balanced share, recent Page-1 winner, >=5 entrants -> Safe Entry
    clean_ls = [Listing("wordpress", f"ok{i}", f"Unique Tool Alpha{i} Beta{i}", f"tool{i}", "u", f"pub{i}",
                        10_000, 3.5, 20, last_updated=NOW - timedelta(days=30),
                        added=NOW - timedelta(days=200 if i == 0 else 1000)) for i in range(6)]
    n_safe = Niche(3, "clean", ["clean"], clean_ls)
    metrics.measure(n_safe, "wordpress")
    metrics.apply_gates(n_safe, "wordpress")
    n_safe.metrics["cohort"] = {"entrants": 10, "successes": 2, "obs": 2.0, "expected": 1.0}
    assert metrics.assign_lane(n_safe) == "safe_entry"


def test_pava_isotonic_age_curve_is_monotone():
    from app import cohorts
    # Non-monotone raw data (dip at 300d) must become strictly non-decreasing after PAVA
    pts = ([(120.0, 0.0, 1.0)] * 18 + [(120.0, 1.0, 1.0)] * 2
           + [(300.0, 0.0, 1.0)] * 19 + [(300.0, 1.0, 1.0)] * 1
           + [(600.0, 0.0, 1.0)] * 14 + [(600.0, 1.0, 1.0)] * 6)
    curve = cohorts.isotonic_age_curve(pts)
    assert curve(120.0) <= curve(300.0) <= curve(600.0)
    assert 0.0 < curve(120.0) < curve(600.0) < 0.95


def test_backtest_logloss_publisher_bootstrap_and_calibration_status():
    from app import cohorts
    noise = cohorts.backtest(_bt_niches([1.0] * 16, lambda r, m: r.choice([0, 4, 8, 12]), seed=3))
    assert noise["status"] == "ok"
    assert "logloss" in noise and "logloss_gain" in noise
    assert noise["calibration_status"] == "Ranking-Only"
    assert "skill_ci_publisher" in noise


def test_paid_only_helper():
    from app import cohorts
    a_paid = Listing("atlassian", "p", "P", "P", "u", "v", 100, 4.5, 5, extra={"payment": "atlassian"})
    a_free = Listing("atlassian", "f", "F", "F", "u", "v", 100, 4.5, 5, extra={"payment": "free"})
    w_any = wp("w1", 1000, 4.5, 10, 10)
    assert cohorts._is_paid(a_paid, "atlassian") is True
    assert cohorts._is_paid(a_free, "atlassian") is False
    assert cohorts._is_paid(w_any, "wordpress") is None


def test_reviews_external_wall_filter_and_strict_workarounds():
    from app import reviews
    n = Niche(0, "timesheet", ["timesheet"], [wp("p1", 10_000, 3.5, 20, 10)])
    revs = {"p1": [
        {"rating": 1, "title": "503 outage", "body": "Server down with 503 outage all morning."},
        {"rating": 1, "title": "Buggy", "body": "Crashes every time I click save on a worklog."},
        {"rating": 2, "title": "Had to hack it", "body": "Missing weekly approval so we are exporting to CSV and using spreadsheets instead."},
    ]}
    out = reviews.mine(n, revs)
    assert out["external_walls_filtered"] == 1
    assert out["negative_reviews"] == 2
    assert out["workarounds"]["count"] == 1
    assert "exporting to CSV" in out["workarounds"]["quotes"][0]
    # Plain bug report alone must report 0 workarounds (strict matching)
    out2 = reviews.mine(n, {"p1": [{"rating": 1, "title": "Broken", "body": "App crashes on load after update."}]})
    assert out2["workarounds"]["count"] == 0


def test_inconclusive_test_contract_and_personal_brier(tmp_db):
    from app import calibration
    store = tmp_db
    _run_with(store)
    card = {"run_id": "r1", "platform": "wordpress", "niche_label": "forms · contact",
            "niche_keywords": ["contact form", "forms"], "p_engine": 0.04, "theory": "t", "hypothesis": "h",
            "metric": "pre-orders", "threshold": 3, "deadline": "2026-12-13",
            "sample_metric": "waitlist visitors", "min_sample": 150, "p_user": 0.25}
    tid = store.create_test(card)
    assert store.get_test(tid)["intact"]
    # Sample reached (20) < min_sample (150) -> Inconclusive, does NOT update niche odds
    closed = store.close_test(tid, 0, "barely any traffic", sample_reached=20)
    assert closed["status"] == "inconclusive"
    s = calibration.summary("wordpress")
    assert s["counts"]["inconclusive"] == 1
    assert s["tests"][0]["niche_posterior"]["posterior"] == pytest.approx(0.04)
    # Tampering with locked min_sample breaks hash integrity
    with store.conn() as c:
        c.execute("UPDATE tests SET min_sample=10 WHERE id=?", (tid,))
    assert not store.get_test(tid)["intact"]


# ---------------------------------------------------------------------------
# v5.2: Selected QuantScope upgrades (Rules 6, 12, 14, 18, 19, 26, 29, 30, 31, 35)
# ---------------------------------------------------------------------------
def test_vendor_reply_rate_spread_and_google_spreadsheets_workaround():
    from app import reviews
    n = Niche(0, "capacity", ["capacity"], [wp("p1", 10_000, 3.5, 20, 10)])
    metrics.measure(n, "wordpress")
    revs = {"p1": [
        {"rating": 1, "title": "1★", "body": "We surrendered and are now using Google Spreadsheets instead because it is full of bugs.", "responded": False},
        {"rating": 1, "title": "1★", "body": "Crashes when saving worklogs every single week.", "responded": False},
        {"rating": 2, "title": "2★", "body": "Slow and missing sprint capacity export.", "responded": False},
        {"rating": 2, "title": "2★", "body": "Support never answers tickets about broken plans.", "responded": False},
        {"rating": 3, "title": "3★", "body": "Too confusing and bloated interface for small teams.", "responded": True},
        {"rating": 5, "title": "5★", "body": "Works fine for us.", "responded": False},
    ]}
    out = reviews.mine(n, revs)
    assert out["vendor_response_rate"] == pytest.approx(0.2)
    assert out["low_star_share"] == pytest.approx(4 / 6, abs=0.01)
    assert out["rating_spread"] > 1.0
    assert out["workarounds"]["count"] == 1
    assert any("Inattentive incumbents" in g for g in reviews.structural_gaps(n, "atlassian"))


def test_switching_cost_generalist_and_per_usage_diagnostics():
    # High switching cost + generalist enterprise suite + abandoned share
    ls = [
        Listing("atlassian", f"k{i}", f"Enterprise PPM Suite Backup Migration {i}",
                f"enterprise ppm suite backup migration {i}", "u", f"v{i}",
                5000 if i == 0 else (1500 if i == 1 else 500), 3.5, 20, last_updated=NOW - timedelta(days=500 if i == 1 else 20))
        for i in range(4)
    ]
    n = Niche(0, "backup · migration · ppm", ["backup", "migration", "ppm"], ls)
    metrics.measure(n, "atlassian")
    metrics.apply_gates(n, "atlassian")
    assert n.metrics["switching_cost"] == "HIGH"
    assert n.metrics["generalist_share"] >= 0.5
    assert any("Generalist suites" in f for f in n.flags)
    assert any("High switching cost" in f for f in n.flags)

    # Apify per-usage-only niche -> flat-rate pricing wedge flag
    ap_ls = [Listing("apify", f"a{i}", f"Jobs Scraper {i}", f"jobs scraper {i}", "u", f"u{i}", 500, 4.5, 5,
                     last_updated=NOW - timedelta(days=10),
                     extra={"categories": ["JOBS"], "pricing": {"model": "PAY_PER_EVENT"}}) for i in range(4)]
    na = Niche(1, "jobs · scraper", ["jobs"], ap_ls)
    metrics.measure(na, "apify")
    metrics.apply_gates(na, "apify")
    assert na.metrics["switching_cost"] == "LOW"
    assert na.metrics["per_usage_only"] is True
    assert any("predictable flat tier" in f for f in na.flags)


def test_rule29_positioning_score():
    from app.pipeline import positioning_score
    niche = {
        "label": "capacity · planning · resource",
        "competitors": [
            {"title": "Sprint Capacity Planner for Jira"},
            {"title": "Team Resource Capacity Tracker"},
            {"title": "Generic Enterprise PPM Portfolio Suite"},
            {"title": "Generic Enterprise PPM Gantt Manager"},
        ],
        "metrics": {"cohort": {"winners": [{"title": "Capacity Planning for Jira"}]}},
    }
    good = positioning_score(niche, "Capacity Planner for Jira — Fast Auto-Save Team Sprint Grid")
    generic = positioning_score(niche, "Generic Enterprise PPM Portfolio Gantt Suite")
    assert good["distinctiveness"] > generic["distinctiveness"]
    assert good["sim_top"] > good["sim_typical"]


def test_ship_plan_and_hours_locked_in_test_contract(tmp_db):
    store = tmp_db
    _run_with(store)
    card = {"run_id": "r1", "platform": "wordpress", "niche_label": "forms · contact",
            "niche_keywords": ["contact form"], "p_engine": 0.04, "theory": "t", "hypothesis": "h",
            "metric": "real installs", "threshold": 15, "deadline": "2026-12-15",
            "sample_metric": "demo views", "min_sample": 100, "p_user": 0.2,
            "ship_plan": "Tue 9am — scaffold plugin", "est_hours": 10.0}
    tid = store.create_test(card)
    t = store.get_test(tid)
    assert t["intact"] and t["ship_plan"] == "Tue 9am — scaffold plugin" and t["est_hours"] == 10.0
    closed = store.close_test(tid, 18, "worked!", sample_reached=150, actual_hours=14.5)
    assert closed["status"] == "pass" and closed["actual_hours"] == 14.5


def test_positioning_api_endpoint(tmp_db):
    from fastapi.testclient import TestClient
    from app import main
    _run_with(tmp_db)
    client = TestClient(main.app)
    r = client.post("/api/positioning", json={"run_id": "r1", "niche_label": "forms · contact",
                                              "draft_text": "Fast Contact Forms Builder for WordPress"})
    assert r.status_code == 200
    body = r.json()
    assert "sim_top" in body and "distinctiveness" in body and "verdict" in body


# ---------------------------------------------------------------------------
# v5.3: SVD-LSA stability, Atlassian official ranks, Safe Entry full playbooks
# ---------------------------------------------------------------------------
def test_svd_lsa_build_niches_and_assign_consistency():
    from app import niches
    topics = [
        ("gantt roadmap timeline schedule", "gantt"),
        ("timesheet worklog billing hours", "time"),
        ("diagram flowchart bpmn uml", "diag"),
        ("backup restore snapshot archive", "bak"),
        ("poker estimation agile sprint", "pok"),
        ("pdf word excel export report", "exp"),
        ("crm leads sales pipeline deals", "crm"),
        ("qa test cases execution matrix", "qa"),
        ("asset inventory cmdb hardware", "cmdb"),
        ("calendar booking events shift", "cal"),
    ]
    ls = [
        Listing("atlassian", f"{pfx}{i}", f"{txt} app {i}", f"{txt} cloud tool {i}", "u", f"v{pfx}{i}", 500, 4.5, 10)
        for txt, pfx in topics for i in range(6)
    ]
    ns0, m0 = niches.build_niches(ls, "atlassian", seed=0)
    ns1, _ = niches.build_niches(ls, "atlassian", seed=1)
    assert m0.svd is not None
    assert len(ns0) >= 6 and len(ns1) >= 6
    # Assigning a new item through vec -> svd -> normalize -> km must map into the matching cluster
    probe = Listing("atlassian", "probe", "Gantt Roadmap Timeline", "gantt roadmap timeline schedule", "u", "vp", 10, None, 0)
    cid = m0.assign([probe])[0]
    assert cid is not None
    by_id = {n.id: n for n in ns0}
    assert any(k in by_id[cid].label for k in ("gantt", "roadmap", "timeline", "schedule"))


def test_assign_atlassian_ranks_and_niche_counts():
    ls = [
        Listing("atlassian", f"k{i}", f"App {i}", f"desc {i}", "u", f"v{i}", 500, 4.5, 10,
                last_updated=NOW - timedelta(days=10), added=NOW - timedelta(days=200))
        for i in range(4)
    ]
    metrics.assign_atlassian_ranks(ls, {"top_grossing": {"k0": 12, "k2": 140}, "trending": {"k2": 45}})
    assert ls[0].extra["top_grossing_rank"] == 12
    assert ls[2].extra["trending_rank"] == 45
    assert "top_grossing_rank" not in ls[1].extra
    n = Niche(0, "test", ["test"], ls)
    metrics.measure(n, "atlassian")
    assert n.metrics["top_grossing_count"] == 2
    assert n.metrics["trending_count"] == 1
    assert n.metrics["top_grossing_share"] == pytest.approx(0.5)


def test_playbook_generated_for_ranked_safe_entry_niches():
    from app import pipeline
    ls = [
        Listing("atlassian", f"k{i}", f"Unique Tool Alpha{i}", f"tool {i}", "u", f"pub{i}", 500, 3.5, 20,
                last_updated=NOW - timedelta(days=20), added=NOW - timedelta(days=200 if i == 0 else 900))
        for i in range(5)
    ]
    n = Niche(0, "capacity · sprint", ["capacity", "sprint"], ls)
    metrics.measure(n, "atlassian")
    metrics.apply_gates(n, "atlassian")
    _cohort(n, 10, 2, winners=[150, 250])
    n.metrics["lane"] = metrics.assign_lane(n)
    ev.simulate([n], "atlassian", {"p_ref": 0.1, "k": 4, "winner_demands": [150, 250], "owner_effect": {"hurts": False}})
    pb = pipeline._playbook(n, "atlassian")
    assert pb["thesis"] and pb["wedge"] and pb["test"] and pb["kill"] and len(pb["if_pass_next_30d"]) >= 3


# ---------------------------------------------------------------------------
# v5.4: Live buyer-intent, Supply Gate, JAC/WP pain threads, 3 wedges, Tied Tiers
# ---------------------------------------------------------------------------
def test_free_info_trap_and_supply_gate_verdicts():
    from app import buyer_intent as bi
    trap, terms = bi.is_free_info_trap("free jira time tracking tutorial")
    assert trap and "free" in terms and "tutorial" in terms
    blocked = bi.score_supply_gate("free jira time tracking tutorial", 10, [])
    assert blocked["verdict"] == "BLOCKED"

    # Low exact-match titles + weak/stale top-5 -> OPEN WEDGE
    weak_items = [
        {"title": "Sprint Capacity Grid", "url": "u1", "rating": 3.1, "weak": True},
        {"title": "Generic Enterprise PPM", "url": "u2", "rating": 3.4, "weak": True},
        {"title": "Old Worklog Tool", "url": "u3", "rating": 3.5, "weak": True},
    ]
    opened = bi.score_supply_gate("jira sprint capacity planner", 18, weak_items)
    assert opened["verdict"] == "OPEN WEDGE" and opened["exact_title_matches"] <= 1 and opened["weak_top5"] == 3

    # Saturated exact-match titles + 0 weak top-5 -> CROWDED
    strong_items = [{"title": f"Jira Gantt Chart Planner {i}", "url": f"u{i}", "rating": 4.8, "weak": False} for i in range(8)]
    crowded = bi.score_supply_gate("jira gantt chart planner", 120, strong_items)
    assert crowded["verdict"] == "CROWDED" and crowded["exact_title_matches"] >= 6


def test_atlassian_jac_in_progress_landlord_warning_and_votes():
    from app import buyer_intent as bi
    payload = {
        "total": 27,
        "issues": [
            {"key": "JRACLOUD-91572", "fields": {"summary": "Drill down to subtask in Timeline",
             "status": {"name": "In Progress"}, "votes": {"votes": 1847}, "updated": "2026-11-28T10:00:00Z"}},
            {"key": "JRACLOUD-90363", "fields": {"summary": "Plan team capacity without spreadsheet workaround",
             "status": {"name": "Gathering Interest"}, "votes": {"votes": 227}, "updated": "2026-11-20T10:00:00Z"}},
        ],
    }
    parsed = bi.parse_atlassian_jac_payload(payload)
    assert parsed["total_open"] == 27
    assert len(parsed["in_progress_warnings"]) == 1 and parsed["in_progress_warnings"][0]["key"] == "JRACLOUD-91572"
    assert len(parsed["threads"]) == 1 and parsed["threads"][0]["votes"] == 227
    assert parsed["threads"][0]["workaround_cue"] is True


def test_wp_support_rss_parser_and_workaround_tag():
    from app import buyer_intent as bi
    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item><title>Looking for alternative — CSV export broken</title>
        <link>https://wordpress.org/support/topic/1/</link>
        <description>Had to use a spreadsheet workaround manually.</description>
        <pubDate>Mon, 30 Nov 2026 10:00:00 +0000</pubDate></item>
      <item><title>Color button alignment</title>
        <link>https://wordpress.org/support/topic/2/</link>
        <description>Small padding question.</description>
        <pubDate>Sun, 29 Nov 2026 10:00:00 +0000</pubDate></item>
    </channel></rss>"""
    rows = bi.parse_wp_support_rss(rss, "Booking Pro")
    assert len(rows) == 2
    assert rows[0]["workaround_cue"] is True and rows[1]["workaround_cue"] is False
    assert rows[0]["url"] == "https://wordpress.org/support/topic/1/"


def test_three_wedges_compressor_produces_three_distinct_wedges():
    from app import buyer_intent as bi
    niche = {
        "label": "time tracking · resource · capacity",
        "metrics": {"leader": {"title": "Tempo Capacity Planner"}, "connect_share": 0.45,
                    "underserved_share": 0.77, "abandoned_share": 0.05, "listings": 14},
        "unmet_needs": {"workarounds": {"count": 1, "quotes": ["We surrendered and use Google Spreadsheets instead."]},
                        "negative_reviews": 9, "themes": [{"theme": "Breaks / bugs", "share": 0.5}]},
        "competitors": [{"title": "Tempo Capacity Planner"}],
    }
    qs = [{"query": "tempo alternative", "intent": "switching", "verdict": "OPEN WEDGE"}]
    pain = {"threads": [{"source": "Atlassian JAC", "title": "Plan sprint capacity per team", "votes": 227}]}
    wedges = bi.build_three_wedges(niche, qs, pain, "atlassian")
    assert len(wedges) == 3
    assert len({w["angle"] for w in wedges}) == 3
    assert all(w["theory"] and w["hypothesis"] and w["mvp_scope"] for w in wedges)
    assert "Forge" in wedges[2]["angle"]


def test_tied_tier_banding_preserves_frozen_ranks():
    # Two close top niches -> both Tier A; one tiny niche -> Tier C; rank order untouched
    n1 = Niche(0, "big1", ["big1"], [wp(f"a{i}", 50_000, 3.2, 20, 30) for i in range(5)])
    n2 = Niche(1, "big2", ["big2"], [wp(f"b{i}", 48_000, 3.3, 20, 30) for i in range(5)])
    n3 = Niche(2, "small", ["small"], [wp(f"c{i}", 5_000, 3.7, 20, 30) for i in range(5)])
    for n in (n1, n2, n3):
        metrics.measure(n, "wordpress")
        metrics.apply_gates(n, "wordpress")
        _cohort(n, 20, 4 if n is not n3 else 0, winners=[20_000, 30_000] if n is not n3 else [])
    ev.simulate([n1, n2, n3], "wordpress", {"p_ref": 0.05, "k": 4, "winner_demands": [2000, 3000], "owner_effect": {"hurts": False}})
    assert {n1.ev["rank"], n2.ev["rank"]} == {1, 2}
    assert n1.ev["tier"] == "Tier A" and n2.ev["tier"] == "Tier A"
    assert n3.ev["rank"] == 3 and n3.ev["tier"] in ("Tier B", "Tier C")


def test_deepdive_and_query_audit_api_endpoints(tmp_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app import buyer_intent as bi, main
    _run_with(tmp_db)

    async def fake_dd(niche, platform, refresh=False):
        return {"niche_label": niche["label"], "platform": platform, "queries": [], "pain": {"threads": [], "in_progress_warnings": []}, "wedges": [{"slot": 1, "angle": "Test", "title": "W1", "target_query": "forms", "evidence": "e", "mvp_scope": "m", "theory": "t", "hypothesis": "h"}]}

    async def fake_qa(query, platform):
        return {"platform": platform, "primary": bi.score_supply_gate(query, 0, []), "related": [], "pain": {"threads": [], "in_progress_warnings": []}}

    monkeypatch.setattr(bi, "deep_dive", fake_dd)
    monkeypatch.setattr(bi, "audit_query_standalone", fake_qa)
    client = TestClient(main.app)

    r1 = client.post("/api/deepdive", json={"run_id": "r1", "niche_label": "forms · contact"})
    assert r1.status_code == 200 and len(r1.json()["wedges"]) == 1

    r2 = client.post("/api/query-audit", json={"platform": "atlassian", "query": "free jira tutorial"})
    assert r2.status_code == 200 and r2.json()["primary"]["verdict"] == "BLOCKED"

    r3 = client.get("/api/tests/draft", params={"run_id": "r1", "label": "forms · contact", "theory": "Custom theory", "hypothesis": "Custom hyp"})
    assert r3.status_code == 200 and r3.json()["theory"] == "Custom theory" and r3.json()["hypothesis"] == "Custom hyp"


# ---------------------------------------------------------------------------
# v5.5: 5-star fix, sentiment decay, cross-incumbent breadth, buildability, pricing corridor
# ---------------------------------------------------------------------------
def test_atlassian_live_supply_uses_native_5star_scale_and_staleness():
    from app import buyer_intent as bi
    tempo = {
        "key": "tempo-cap",
        "name": "Capacity Planner | Tempo",
        "_links": {"alternate": {"href": "/apps/tempo"}},
        "_embedded": {
            "reviews": {"averageStars": 3.65625, "count": 200},
            "distribution": {"totalInstalls": 9119},
            "lastModified": "2026-11-19T17:07:57Z",
        },
    }
    parsed = bi.parse_atlassian_search_addon(tempo, now=NOW)
    assert parsed["rating"] == pytest.approx(3.66)
    assert parsed["weak"] is True and parsed["stale"] is False

    stale_app = {
        "key": "old-app",
        "name": "Old Healthy App",
        "_links": {"alternate": {"href": "/apps/old"}},
        "_embedded": {
            "reviews": {"averageStars": 4.6, "count": 40},
            "distribution": {"totalInstalls": 500},
            "lastModified": "2023-05-01T00:00:00Z",
        },
    }
    p2 = bi.parse_atlassian_search_addon(stale_app, now=NOW)
    assert p2["rating"] == pytest.approx(4.6) and p2["stale"] is True and p2["weak"] is True


def test_sentiment_decay_and_bleeding_incumbent_flag():
    from app import reviews
    # Lifetime 4.5★ app suddenly getting 1-2★ reviews in last 90 days -> bleeding_incumbents=True
    n = Niche(0, "capacity", ["capacity"], [wp("p1", 10_000, 4.5, 100, 10)])
    metrics.measure(n, "wordpress")
    recent_date = (NOW - timedelta(days=30)).strftime("%Y-%m-%d")
    revs = {"p1": [
        {"rating": 1, "date": recent_date, "title": "1★", "body": "Broke after update and price doubled."},
        {"rating": 2, "date": recent_date, "title": "2★", "body": "Slow and confusing after redesign."},
        {"rating": 1, "date": recent_date, "title": "1★", "body": "Crashes every sprint planning session."},
        {"rating": 2, "date": recent_date, "title": "2★", "body": "Missing CSV export now paywalled."},
        {"rating": 3, "date": recent_date, "title": "3★", "body": "Used to love it, now buggy and expensive."},
    ]}
    out = reviews.mine(n, revs)
    assert out["recent_rating_180d"] == pytest.approx(1.8)
    assert out["sentiment_delta"] <= -2.0
    assert out["bleeding_incumbents"] is True
    assert any("Bleeding incumbents" in g for g in reviews.structural_gaps(n, "atlassian"))


def test_cross_incumbent_complaint_breadth():
    from app import reviews
    n = Niche(0, "charts", ["charts"], [wp("p1", 10_000, 3.5, 20, 10), wp("p2", 8_000, 3.6, 20, 10), wp("p3", 5_000, 3.7, 20, 10)])
    metrics.measure(n, "wordpress")
    revs = {
        "p1": [{"rating": 1, "title": "Broken", "body": "App crashes with error on load."}],
        "p2": [{"rating": 2, "title": "Buggy", "body": "Constant bug and broken charts after update."}],
        "p3": [{"rating": 1, "title": "Errors", "body": "Stopped working with fatal error today."}],
    }
    out = reviews.mine(n, revs)
    top_t = out["themes"][0]
    assert top_t["apps_affected"] == 3 and top_t["apps_total"] == 3
    assert any("Systemic pain across rivals" in g for g in reviews.structural_gaps(n, "atlassian"))


def test_solo_ai_buildability_classifier():
    fast_n = Niche(0, "time tracking · resource · capacity", ["time tracking", "capacity"], [wp(f"f{i}", 10_000, 3.5, 20, 10) for i in range(4)])
    heavy_n = Niche(1, "two-way · sync · integration", ["two-way", "sync"], [wp(f"h{i}", 10_000, 3.5, 20, 10) for i in range(4)])
    metrics.measure(fast_n, "atlassian")
    metrics.measure(heavy_n, "atlassian")
    assert fast_n.metrics["buildability"] == "FAST"
    assert heavy_n.metrics["buildability"] == "HEAVY"


def test_pricing_corridor_and_free_top5_share():
    from app import reviews
    ls = [
        Listing("atlassian", f"k{i}", f"App {i}", f"capacity tool {i}", "u", f"v{i}", 500 - i * 50, 3.6, 20,
                last_updated=NOW - timedelta(days=20), added=NOW - timedelta(days=400),
                extra={"payment": "atlassian", "connect": False})
        for i in range(5)
    ]
    n = Niche(0, "capacity", ["capacity"], ls)
    metrics.measure(n, "atlassian")
    n.metrics["price_min_25u"] = 65.0
    n.metrics["price_max_25u"] = 180.0
    assert n.metrics["free_top5_share"] == 0.0
    assert any("High price floor" in g for g in reviews.structural_gaps(n, "atlassian"))


# ---------------------------------------------------------------------------
# v5.6: Blattberg-Hoch 50/50 blend, EVSI/power, contestability, pre-mortem & attribution
# ---------------------------------------------------------------------------
def test_blattberg_hoch_blend_and_disagreement_detection():
    from app import calibration
    ranked = [
        {"label": "n1", "ev": {"rank": 1}, "metrics": {"lane": "safe_entry"}},
        {"label": "n2", "ev": {"rank": 2}, "metrics": {"lane": "safe_entry"}},
        {"label": "n3", "ev": {"rank": 3}, "metrics": {"lane": "safe_entry"}},
        {"label": "n4", "ev": {"rank": 4}, "metrics": {"lane": "caution"}},
        {"label": "n5", "ev": {"rank": 5}, "metrics": {"lane": "caution"}},
    ]
    # Human strongly disagrees on #1 (rates 1/5) and loves #5 (rates 5/5) while aligning on #2 (5/5)
    out = calibration.blattberg_hoch_blend(ranked, {"n1": 1, "n2": 5, "n5": 5})
    assert out["items"][0]["label"] == "n2"  # top blended (high model + high human)
    dis_labels = {d["label"] for d in out["disagreements"]}
    assert "n1" in dis_labels and "n5" in dis_labels


def test_power_evsi_separates_strong_from_underpowered_tests():
    from app import calibration
    strong = calibration.test_power_evsi(0.05, 4000.0, threshold=5, min_sample=60)
    assert strong["verdict"] == "STRONG TEST"
    assert strong["power"] >= 0.65 and strong["false_positive"] <= 0.15
    assert strong["post_if_pass"] > 0.25 and strong["post_if_kill"] < 0.03
    assert strong["evsi_mrr"] > 0

    weak = calibration.test_power_evsi(0.05, 4000.0, threshold=3, min_sample=8)
    assert weak["verdict"] in ("WEAK / NOISY", "MODERATE")
    assert weak["power"] < strong["power"]


def test_late_mover_contestability_metric():
    from app import reviews
    # Contestable: newer half holds 70% of demand and higher ratings than aging veterans
    ls_c = [
        Listing("atlassian", f"old{i}", f"Old {i}", f"tool {i}", "u", f"v{i}", 300, 3.4, 20,
                last_updated=NOW - timedelta(days=30), added=NOW - timedelta(days=1500 + i * 50))
        for i in range(4)
    ] + [
        Listing("atlassian", f"new{i}", f"New {i}", f"tool {i}", "u", f"vn{i}", 800, 4.7, 20,
                last_updated=NOW - timedelta(days=10), added=NOW - timedelta(days=200 + i * 30))
        for i in range(4)
    ]
    nc = Niche(0, "contest", ["contest"], ls_c)
    metrics.measure(nc, "atlassian")
    assert nc.metrics["contestability"] == "CONTESTABLE"
    assert nc.metrics["late_mover_rating_diff"] > 1.0
    assert any("Contestable market" in g for g in reviews.structural_gaps(nc, "atlassian"))

    # Entrenched: veterans hold 99% of demand and higher ratings
    ls_e = [
        Listing("atlassian", f"eo{i}", f"Vet {i}", f"tool {i}", "u", f"v{i}", 5000, 4.8, 100,
                last_updated=NOW - timedelta(days=10), added=NOW - timedelta(days=1600 + i * 30))
        for i in range(4)
    ] + [
        Listing("atlassian", f"en{i}", f"Kid {i}", f"tool {i}", "u", f"vn{i}", 20, 3.9, 5,
                last_updated=NOW - timedelta(days=10), added=NOW - timedelta(days=150 + i * 20))
        for i in range(4)
    ]
    ne = Niche(1, "entrenched", ["entrenched"], ls_e)
    metrics.measure(ne, "atlassian")
    assert ne.metrics["contestability"] == "ENTRENCHED"


def test_premortem_locked_and_failure_cause_attribution_preserves_old_hash(tmp_db):
    from app import calibration
    store = tmp_db
    _run_with(store)
    # Pre-v5.6 test (no premortem) must remain intact
    old_id = store.create_test({"run_id": "r1", "platform": "wordpress", "niche_label": "forms · contact",
                                "niche_keywords": ["forms"], "p_engine": 0.05, "theory": "t", "hypothesis": "h",
                                "metric": "installs", "threshold": 5, "deadline": "2026-12-15"})
    assert store.get_test(old_id)["intact"]

    # v5.6 test with locked premortem + failure_cause attribution on kill
    new_id = store.create_test({"run_id": "r1", "platform": "wordpress", "niche_label": "forms · contact",
                                "niche_keywords": ["forms"], "p_engine": 0.05, "theory": "t", "hypothesis": "h",
                                "metric": "installs", "threshold": 5, "deadline": "2026-12-15",
                                "premortem": "Admins ignore direct install links without Marketplace badge."})
    assert store.get_test(new_id)["intact"]
    closed = store.close_test(new_id, 1, "low clicks", failure_cause="distribution")
    assert closed["status"] == "kill" and closed["failure_cause"] == "distribution"
    s = calibration.summary("wordpress")
    row = next(t for t in s["tests"] if t["id"] == new_id)
    assert "Distribution miss" in (row["next_action"] or "")
    # Tampering with locked premortem breaks hash integrity
    with store.conn() as c:
        c.execute("UPDATE tests SET premortem='edited' WHERE id=?", (new_id,))
    assert not store.get_test(new_id)["intact"]


def test_v56_api_endpoints_blind_and_power(tmp_db):
    from fastapi.testclient import TestClient
    from app import main
    _run_with(tmp_db)
    client = TestClient(main.app)
    r1 = client.post("/api/runs/r1/blind", json={"niche_label": "forms · contact", "score": 5})
    assert r1.status_code == 200 and r1.json()["scores"]["forms · contact"] == 5
    r2 = client.get("/api/runs/r1/blind")
    assert r2.status_code == 200 and r2.json()["scores"]["forms · contact"] == 5
    r3 = client.post("/api/tests/power", json={"p_prior": 0.05, "if_works_mrr": 4000, "threshold": 5, "min_sample": 60})
    assert r3.status_code == 200 and r3.json()["verdict"] == "STRONG TEST"


def _v60_sample_niche(label="time tracking · resource · capacity", lane="safe_entry", build="FAST", mrr=2500.0, rank=1):
    return {
        "label": label,
        "keywords": [w.strip() for w in label.split("·")],
        "metrics": {
            "lane": lane,
            "buildability": build,
            "contestability": "HIGH CONTESTABILITY",
            "measured_price_25u": 45.0,
            "price_min_25u": 25.0,
            "price_max_25u": 110.0,
            "leader": {"title": "Tempo Planner - Resource Management"},
            "cohort": {"winners": [{"title": "Capacity Tracker for Jira Cloud", "demand": 400}]},
        },
        "ev": {"rank": rank, "odds_p50": 0.06, "if_works_mrr_p50": mrr, "mrr_p25": 120.0},
        "unmet_needs": {
            "themes": [{"theme": "slow bloated UI", "share": 0.4}],
            "workarounds": {"count": 2, "quotes": ["We export sprint capacity to Google Sheets every Monday."]},
        },
        "competitors": [
            {"title": "Tempo Planner - Resource Management", "url": "https://marketplace.atlassian.com/apps/1211881/tempo-planner", "demand": 6000},
            {"title": "BigPicture - Project Management", "url": "https://marketplace.atlassian.com/apps/1212259/bigpicture", "demand": 5000},
            {"title": "Generic Resource Helper", "url": "https://marketplace.atlassian.com/apps/999/generic", "demand": 150},
        ],
    }


def test_v60_recommend_categories_all_platforms():
    from app import launch_optimizer
    n = _v60_sample_niche()
    r_atl = launch_optimizer.recommend_categories(n, "atlassian")
    assert r_atl["target_min"] == 2 and r_atl["target_max"] == 3
    assert len(r_atl["recommended"]) >= 2

    r_ap = launch_optimizer.recommend_categories({"label": "lead · email · b2b", "keywords": ["lead", "email", "b2b"], "competitors": []}, "apify")
    assert r_ap["recommended"][0]["name"] == "LEAD_GENERATION"


def test_v60_audit_listing_penalizes_cold_paid_single_cat_and_rewards_strong_launch():
    from app import launch_optimizer
    n = _v60_sample_niche()

    weak = launch_optimizer.audit_listing(
        n, "atlassian",
        app_name="MyTool",
        tagline="A tool for Jira.",
        categories=["Time tracking"],
        pricing_mode="paid_only",
        has_beachhead=False,
    )
    assert weak["score"] < 55
    assert weak["verdict"] == "FIX HIGH-LEVERAGE GAPS"
    chk_map = {c["id"]: c for c in weak["checks"]}
    assert chk_map["pricing"]["status"] == "fail"
    assert chk_map["surface"]["status"] in ("warn", "fail")

    strong = launch_optimizer.audit_listing(
        n, "atlassian",
        app_name="SprintCap — Jira Sprint Capacity & Resource Planner",
        tagline="Instant auto-save sprint capacity and team resource planning grid for Jira Cloud, replacing Monday Google Sheets workarounds in under 2 minutes.",
        categories=["Time tracking", "Project management", "Reports"],
        pricing_mode="free_beachhead",
        has_beachhead=False,
    )
    assert strong["score"] >= 85
    assert strong["verdict"] == "READY TO SHIP"
    smap = {c["id"]: c for c in strong["checks"]}
    assert smap["pricing"]["status"] == "pass"
    assert smap["subtitle"]["status"] == "pass"
    assert smap["surface"]["status"] == "pass"

    # Paid-only becomes PASS once the builder already has an active beachhead
    warm_paid = launch_optimizer.audit_listing(
        n, "atlassian",
        app_name="SprintCap — Jira Sprint Capacity & Resource Planner",
        tagline="Instant auto-save sprint capacity and team resource planning grid for Jira Cloud, replacing Monday Google Sheets workarounds in under 2 minutes.",
        categories=["Time tracking", "Project management"],
        pricing_mode="paid_only",
        has_beachhead=True,
    )
    assert {c["id"]: c for c in warm_paid["checks"]}["pricing"]["status"] == "pass"


def test_v60_audit_flags_free_info_trap_tagline():
    from app import launch_optimizer
    n = _v60_sample_niche()
    res = launch_optimizer.audit_listing(
        n, "atlassian",
        app_name="SprintCap — Jira Capacity Planner",
        tagline="A complete how to tutorial and free pdf download guide for Jira sprint capacity management and resource planning teams.",
        categories=["Time tracking", "Project management"],
        pricing_mode="free_beachhead",
    )
    tchk = next(c for c in res["checks"] if c["id"] == "tagline")
    assert tchk["status"] == "warn"
    assert "Free-Info Trap" in tchk["label"]


def test_v60_cold_start_blueprint_uses_live_jac_and_is_tos_clean():
    from app import launch_optimizer
    n = _v60_sample_niche()
    fake_dd = {
        "queries": [{"query": "jira sprint capacity planner", "verdict": "OPEN WEDGE"}],
        "pain": {
            "jac_tickets": [
                {"key": "JRACLOUD-2780", "summary": "Native team capacity per sprint", "votes": 545, "status": "Gathering Interest", "url": "https://jira.atlassian.com/browse/JRACLOUD-2780"}
            ]
        },
    }
    bp = launch_optimizer.cold_start_blueprint(n, "atlassian", fake_dd)
    lu = bp["lead_user_method"]
    assert lu["has_live_threads"] is True
    assert lu["targets"][0]["source"] == "Atlassian JAC"
    assert "JRACLOUD-2780" in lu["outreach_template"]
    rc = bp["review_cliff_spec"]
    assert "zero incentives" in rc["trigger_spec"].lower()
    assert "zero rating-gating" in rc["trigger_spec"].lower()


def test_v60_portfolio_suites_clusters_agile_persona_and_orders_beachhead():
    from app import portfolio
    run = {
        "platform": "atlassian",
        "ranked": [
            _v60_sample_niche("poker · planning · estimation", lane="safe_entry", build="FAST", mrr=1800.0, rank=7),
            _v60_sample_niche("time tracking · resource · capacity", lane="safe_entry", build="MEDIUM", mrr=6200.0, rank=11),
            _v60_sample_niche("dependency · links · dependencies", lane="safe_entry", build="FAST", mrr=3100.0, rank=12),
            _v60_sample_niche("test · testing · qa", lane="caution", build="HEAVY", mrr=5000.0, rank=1),
        ],
    }
    out = portfolio.build_suites(run, tests=[])
    assert out["has_beachhead"] is False
    assert len(out["suites"]) >= 1
    agile = out["suites"][0]
    assert agile["id"] == "agile_delivery"
    assert agile["safe_count"] == 3
    # Shot #1 should pick FAST 1-2d Safe Entry (poker, rank 7), and Shot #2 should pick highest MRR (time tracking)
    assert agile["sequence"][0]["label"] == "poker · planning · estimation"
    assert "Free Beachhead" in agile["sequence"][0]["role"]
    assert agile["sequence"][1]["label"] == "time tracking · resource · capacity"
    assert "Paid Expansion" in agile["sequence"][1]["role"]

    # When a traction-reached beachhead test exists, has_beachhead flips True
    out_bh = portfolio.build_suites(run, tests=[{"platform": "atlassian", "traction_reached": 1}])
    assert out_bh["has_beachhead"] is True
    assert out_bh["beachhead_count"] == 1


def test_v60_api_endpoints_suites_recs_and_launch_audit(tmp_db):
    from fastapi.testclient import TestClient
    from app import main, store
    run_payload = {
        "run_id": "r60",
        "platform": "atlassian",
        "ranked": [
            _v60_sample_niche("poker · planning · estimation", lane="safe_entry", build="FAST", mrr=1800.0, rank=1),
            _v60_sample_niche("time tracking · resource · capacity", lane="safe_entry", build="MEDIUM", mrr=6200.0, rank=2),
        ],
    }
    store.save_run("r60", "https://marketplace.atlassian.com", "atlassian", "Atlassian Cloud", 100, run_payload)
    client = TestClient(main.app)

    rs = client.get("/api/runs/r60/suites")
    assert rs.status_code == 200
    assert rs.json()["suites"][0]["id"] == "agile_delivery"

    rr = client.get("/api/launch-recs", params={"run_id": "r60", "label": "time tracking · resource · capacity"})
    assert rr.status_code == 200
    assert rr.json()["categories"]["target_min"] == 2
    assert "outreach_template" in rr.json()["blueprint"]["lead_user_method"]

    ra = client.post("/api/launch-audit", json={
        "run_id": "r60",
        "niche_label": "time tracking · resource · capacity",
        "app_name": "SprintCap — Jira Sprint Capacity Planner",
        "tagline": "Fast auto-save sprint capacity and team workload planning grid for Jira Cloud teams without spreadsheet exports.",
        "categories": ["Time tracking", "Project management"],
        "pricing_mode": "free_beachhead",
    })
    assert ra.status_code == 200
    assert ra.json()["score"] >= 80
    assert ra.json()["verdict"] == "READY TO SHIP"

    # Backward compatibility of /api/positioning
    rp = client.post("/api/positioning", json={
        "run_id": "r60",
        "niche_label": "time tracking · resource · capacity",
        "draft_text": "SprintCap — Jira Sprint Capacity Planner",
    })
    assert rp.status_code == 200 and "distinctiveness" in rp.json()


def test_v70_judo_shield_and_team_visibility():
    from app import launch_optimizer
    giant_mp = _v60_sample_niche("poker · planning · estimation", lane="safe_entry", build="FAST")
    giant_mp["metrics"]["measured_price_25u"] = 95.0
    giant_mp["metrics"]["leader"] = {"title": "Agile Poker Enterprise", "demand": 8000}
    m1 = launch_optimizer.strategic_moat_signals(giant_mp, "atlassian")
    assert m1["judo_shield"]["tier"] == "HIGH"
    assert m1["team_visibility"]["tier"] == "TEAM-VISIBLE"

    small_adm = {
        "label": "audit · backup · cleanup",
        "keywords": ["audit", "backup", "cleanup"],
        "metrics": {"leader": {"title": "Tiny Audit Log", "demand": 300}, "measured_price_25u": 25.0},
        "competitors": [{"title": "Tiny Audit Log", "demand": 300}],
    }
    m2 = launch_optimizer.strategic_moat_signals(small_adm, "atlassian")
    assert m2["judo_shield"]["tier"] == "LOW"
    assert m2["team_visibility"]["tier"] == "ADMIN-ONLY"

    m_wp = launch_optimizer.strategic_moat_signals(giant_mp, "wordpress")
    assert m_wp["team_visibility"]["tier"] == "WP-POLICY-CAP"


def test_v70_activation_and_pricing_blueprint():
    from app import launch_optimizer
    n = _v60_sample_niche("time tracking · resource · capacity")
    n["metrics"]["measured_price_25u"] = 100.0
    n["metrics"]["price_min_25u"] = 45.0
    n["metrics"]["price_max_25u"] = 180.0
    bp = launch_optimizer.cold_start_blueprint(n, "atlassian")
    ap = bp["activation_and_pricing"]
    assert len(ap["day1_activation"]["endowed_checklist"]) == 3
    assert "33% done" in ap["day1_activation"]["endowed_checklist"][0]
    assert "$45/mo" in ap["pricing_architecture"]["paid_anchor"]
    assert "$45–$180/mo" in ap["pricing_architecture"]["corridor"]


def test_v70_thompson_allocator_exploit_vs_explore():
    from app import allocator
    untested = [
        _v60_sample_niche("poker · planning · estimation", lane="safe_entry", build="FAST", mrr=2200.0, rank=1),
        _v60_sample_niche("dependency · links · dependencies", lane="safe_entry", build="FAST", mrr=2600.0, rank=2),
    ]

    # Case 1: Live app near 3-review cliff with strong early installs -> EXPLOIT
    res_ex = allocator.recommend_next_sprint(
        [{"name": "SprintCap", "niche_label": "time tracking · resource · capacity",
          "installs": 32, "reviews": 2, "sprints_spent": 1, "p_prior": 0.06, "if_works_mrr": 3500.0, "d7_activation_pct": 42.0}],
        untested, "atlassian",
    )
    assert res_ex["recommendation"] == "EXPLOIT"
    assert res_ex["arms"][0]["win_share"] > 0.55

    # Case 2: Stalled app after 3 sprints with 4 installs & 0 reviews -> EXPLORE fresh niche
    res_st = allocator.recommend_next_sprint(
        [{"name": "StalledApp", "niche_label": "audit · cleanup",
          "installs": 4, "reviews": 0, "sprints_spent": 3, "p_prior": 0.05, "if_works_mrr": 2000.0}],
        untested, "atlassian",
    )
    assert res_st["recommendation"] == "EXPLORE"
    assert res_st["arms"][0]["action"] == "EXPLORE"

    # Case 3: Zero live apps yet -> EXPLORE Shot #1
    res_empty = allocator.recommend_next_sprint([], untested, "atlassian")
    assert res_empty["recommendation"] == "EXPLORE"


def test_v70_api_allocator_and_launch_recs(tmp_db):
    from fastapi.testclient import TestClient
    from app import main, store
    run_payload = {
        "run_id": "r70",
        "platform": "atlassian",
        "ranked": [
            _v60_sample_niche("poker · planning · estimation", lane="safe_entry", build="FAST", mrr=2200.0, rank=1),
            _v60_sample_niche("time tracking · resource · capacity", lane="safe_entry", build="MEDIUM", mrr=4200.0, rank=2),
        ],
    }
    store.save_run("r70", "https://marketplace.atlassian.com", "atlassian", "Atlassian Cloud", 100, run_payload)
    client = TestClient(main.app)

    rr = client.get("/api/launch-recs", params={"run_id": "r70", "label": "poker · planning · estimation"})
    assert rr.status_code == 200
    body = rr.json()
    assert "judo_shield" in body["moat_signals"]
    assert "activation_and_pricing" in body["blueprint"]

    ga = client.get("/api/allocator", params={"platform": "atlassian", "run_id": "r70"})
    assert ga.status_code == 200 and ga.json()["recommendation"] == "EXPLORE"

    pa = client.post("/api/allocator", json={
        "platform": "atlassian",
        "run_id": "r70",
        "live_apps": [{"name": "SprintCap", "niche_label": "time tracking · resource · capacity", "installs": 40, "reviews": 2, "sprints_spent": 1, "if_works_mrr": 4200.0}],
    })
    assert pa.status_code == 200 and pa.json()["recommendation"] == "EXPLOIT"


def test_v80_hubspot_router_and_compact_parser():
    from app.router import route
    from app.adapters import hubspot

    t1 = route("https://ecosystem.hubspot.com/marketplace/apps")
    assert t1.platform == "hubspot" and t1.mode == "all"
    t2 = route("https://ecosystem.hubspot.com/marketplace/apps", focus="dedupe")
    assert t2.platform == "hubspot" and t2.mode == "search" and t2.value == "dedupe"

    sample_card = {
        "listingId": 30052541,
        "listingName": "Dedupely — Contact Deduplication",
        "providerName": "Dedupely",
        "companyName": "Dedupely",
        "description": "Find and merge duplicate contacts and deals in HubSpot CRM.",
        "slug": "dedupely",
        "installCount": 1420,
        "products": [{"builtByHubSpot": False, "certified": True, "workflowActions": [{"name": "Merge duplicates"}], "productFeatures": ["CRM"]}],
        "reviewSummary": {"overallRating": 4.7, "reviewCount": 24},
    }
    row = hubspot._compact(sample_card)
    ls = hubspot._to_listing(row)
    assert ls.platform == "hubspot" and ls.id == "dedupely"
    assert ls.demand == 1420.0 and ls.rating == 4.7 and ls.num_ratings == 24
    assert ls.extra["builtByHubSpot"] is False


def test_v80_hubspot_personas_and_categories():
    from app import launch_optimizer, portfolio
    run = {
        "platform": "hubspot",
        "ranked": [
            _v60_sample_niche("dedupe · duplicate · clean", lane="safe_entry", build="FAST", mrr=2800.0, rank=1),
            _v60_sample_niche("workflow · routing · round robin", lane="safe_entry", build="FAST", mrr=3600.0, rank=2),
        ],
    }
    suites = portfolio.build_suites(run, tests=[])
    assert suites["suites"] and suites["suites"][0]["id"] == "revops_crm"

    rec = launch_optimizer.recommend_categories(run["ranked"][0], "hubspot")
    assert rec["target_min"] == 2 and len(rec["recommended"]) >= 2


def test_v80_reverse_saas_and_partner_kit():
    from app import launch_optimizer
    n = _v60_sample_niche("time tracking · resource · capacity")
    n["metrics"]["measured_price_25u"] = 90.0
    bp = launch_optimizer.cold_start_blueprint(n, "atlassian")
    rs = bp["reverse_saas_and_partner"]
    assert rs["fixed_fee_usd"] == 750
    assert "48 hours" in rs["client_pitch"]
    assert "IP & Lifetime License Clause" in rs["ip_clause"]
    assert "partnerdirectory.atlassian.com" in rs["partner_directory_url"]
    assert "48-hour micro-app concierge" in rs["partner_pitch"]

    bp_hs = launch_optimizer.cold_start_blueprint(n, "hubspot")
    assert "ecosystem.hubspot.com/marketplace/solutions" in bp_hs["reverse_saas_and_partner"]["partner_directory_url"]


def test_v90_native_micro_tool_filter():
    from app import arbitrage

    zoom = {"name": "Zoom", "description": "Sync Zoom webinars and meetings with HubSpot contacts.", "installs": 25000, "builtByHubSpot": False}
    slack = {"name": "Slack", "description": "Send HubSpot deal notifications directly inside Slack.", "installs": 40000, "builtByHubSpot": False}
    klaviyo = {"name": "Klaviyo Sync", "description": "Connect Klaviyo email marketing platform with HubSpot.", "installs": 3200, "builtByHubSpot": False}
    hs_own = {"name": "HubSpot Workflows", "description": "Native HubSpot workflow automation.", "installs": 50000, "builtByHubSpot": True}
    assert arbitrage.is_native_micro_tool(zoom)[0] is False
    assert arbitrage.is_native_micro_tool(slack)[0] is False
    assert arbitrage.is_native_micro_tool(klaviyo)[0] is False
    assert arbitrage.is_native_micro_tool(hs_own)[0] is False

    duper = {"name": "Deal Duplicator", "description": "Duplicating a Deal on HubSpot has never been easier.", "installs": 2085, "builtByHubSpot": False}
    audit = {"name": "Portal Audit System", "description": "Automated HubSpot portal audits and workflow mapping.", "installs": 299, "builtByHubSpot": False}
    bulk = {"name": "Lift Bulk Property Upload Tool", "description": "Bulk create HubSpot properties from CSV.", "installs": 286, "builtByHubSpot": False}
    exp = {"name": "Conversations Export & Analytics", "description": "Bulk conversation exports for HubSpot.", "installs": 563, "builtByHubSpot": False}
    for app in (duper, audit, bulk, exp):
        ok, build, _ = arbitrage.is_native_micro_tool(app)
        assert ok is True and build.startswith("FAST")


def test_v90_arbitrage_matcher_ranks_wide_open_above_contested():
    from app import arbitrage

    hs = [
        {"name": "Deal Duplicator", "description": "Duplicating a Deal on HubSpot has never been easier.", "installs": 2085, "rating": 4.8, "num_ratings": 20, "builtByHubSpot": False, "url": "https://hs/duper"},
        {"name": "Clone Attack", "description": "Duplicate HubSpot Deals, Contacts, and Tickets.", "installs": 1068, "rating": 4.9, "num_ratings": 12, "builtByHubSpot": False, "url": "https://hs/clone"},
        {"name": "DoCurrencies Plugin", "description": "Updates HubSpot currency exchange rates every day.", "installs": 400, "rating": 4.7, "num_ratings": 9, "builtByHubSpot": False, "url": "https://hs/fx"},
    ]
    zoho = [
        {"id": "z1", "store": "zoho", "title": "Auto Currency Exchange Rate Updater for Zoho CRM", "tagline": "Daily currency exchange rates inside Zoho CRM.", "category": "Finance", "rating": 4.8, "num_ratings": 40, "pricing": "Paid", "published_date": "2026-01-10", "url": "https://zoho/fx"},
    ]
    pipedrive = [
        {"id": "p1", "store": "pipedrive", "title": "Auto Currency Exchange Rate Sync", "tagline": "Daily currency exchange rates updater for Pipedrive deals.", "description": "Auto sync currency rates daily.", "categories": ["Finance"], "rating": 4.8, "num_ratings": 40, "url": "https://pd/fx"},
    ]
    res = arbitrage.find_crm_arbitrage(hs, zoho, pipedrive, target_store="both", include_contested=True)
    assert len(res["gaps"]) == 2
    top = res["gaps"][0]
    bot = res["gaps"][1]
    assert top["workflow_title"] == "Deal Duplicator"
    assert top["hubspot_installs"] == 3153  # clustered Deal Duplicator + Clone Attack
    assert top["best_status"] == "wide_open"
    assert top["zoho"]["rival_count"] == 0 and top["pipedrive"]["rival_count"] == 0
    assert bot["workflow_title"] == "DoCurrencies Plugin"
    assert bot["zoho"]["status"] == "contested" and bot["pipedrive"]["status"] == "contested"
    assert top["arbitrage_score"] > bot["arbitrage_score"]


def test_v90_api_arbitrage_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.adapters import zoho_pipedrive

    async def fake_hs(**_kw):
        return [
            {"name": "Split Test Automation", "description": "Run A/B and multivariate split tests natively in HubSpot workflows.", "installs": 805, "rating": 4.9, "num_ratings": 15, "builtByHubSpot": False, "url": "https://hs/split"},
        ]

    async def fake_zo(**_kw):
        return [
            {"id": "z1", "store": "zoho", "title": "Unrelated Invoice Tool", "tagline": "Send invoices from Zoho CRM.", "category": "Finance", "rating": 5.0, "num_ratings": 3, "pricing": "Paid", "published_date": "2026-08-01", "url": "https://zoho/inv"},
        ]

    async def fake_pd(**_kw):
        return []

    async def fake_kb(**_kw):
        return []

    async def fake_pr(slugs, **_kw):
        return {}

    monkeypatch.setattr(zoho_pipedrive, "load_hubspot_raw", fake_hs)
    monkeypatch.setattr(zoho_pipedrive, "fetch_zoho_crm", fake_zo)
    monkeypatch.setattr(zoho_pipedrive, "fetch_pipedrive", fake_pd)
    monkeypatch.setattr(zoho_pipedrive, "fetch_pipedrive_kb_articles", fake_kb)
    monkeypatch.setattr(zoho_pipedrive, "fetch_hubspot_pricing", fake_pr)

    client = TestClient(main.app)
    r = client.get("/api/arbitrage", params={"target": "both"})
    assert r.status_code == 200
    body = r.json()
    assert body["catalogs"]["hubspot_total"] == 1
    assert len(body["gaps"]) == 1
    assert body["gaps"][0]["best_status"] == "wide_open"
    assert "zoho.com/partners" in body["gaps"][0]["pitch"]["partner_directory_url"]


def test_v100_native_mirage_detector_catches_pipedrive_kb():
    from app import arbitrage

    pd_kb = [
        {"slug": "how-can-i-duplicate-a-deal", "title": "How can i duplicate a deal", "url": "https://support.pipedrive.com/en/article/how-can-i-duplicate-a-deal"},
        {"slug": "how-is-currency-converted-in-pipedrive", "title": "How is currency converted in pipedrive", "url": "https://support.pipedrive.com/en/article/how-is-currency-converted-in-pipedrive"},
        {"slug": "custom-fields-formula-fields", "title": "Custom fields formula fields", "url": "https://support.pipedrive.com/en/article/custom-fields-formula-fields"},
        {"slug": "exporting-data-from-pipedrive", "title": "Exporting data from pipedrive", "url": "https://support.pipedrive.com/en/article/exporting-data-from-pipedrive"},
    ]
    hs = [
        {"name": "Deal Duplicator", "description": "Duplicating a Deal on HubSpot has never been easier.", "installs": 2085, "builtByHubSpot": False, "url": "https://hs/duper"},
        {"name": "DoCurrencies Plugin", "description": "Updates HubSpot currency exchange rates every day.", "installs": 351, "builtByHubSpot": False, "url": "https://hs/fx"},
        {"name": "Split Test Automation", "description": "Run A/B and multivariate split tests natively in HubSpot workflows.", "installs": 805, "builtByHubSpot": False, "url": "https://hs/split"},
        {"name": "Workflow Data Format Actions", "description": "Clean and standardize text, date, and phone number data.", "installs": 551, "builtByHubSpot": False, "url": "https://hs/fmt"},
    ]
    res = arbitrage.find_crm_arbitrage(hs, [], [], target_store="pipedrive", pd_kb_articles=pd_kb, show_mirages=False)
    titles = [g["workflow_title"] for g in res["gaps"]]
    assert "Split Test Automation" in titles
    assert "Workflow Data Format Actions" in titles
    assert "Deal Duplicator" not in titles
    assert "DoCurrencies Plugin" not in titles
    assert res["summary"]["mirages_hidden"] == 2
    assert res["summary"]["mirages_detected"] == 2

    res_all = arbitrage.find_crm_arbitrage(hs, [], [], target_store="pipedrive", pd_kb_articles=pd_kb, show_mirages=True)
    by_t = {g["workflow_title"]: g for g in res_all["gaps"]}
    assert by_t["Deal Duplicator"]["pipedrive"]["native_check"]["risk"] == "NATIVE_MIRAGE"
    assert by_t["Split Test Automation"]["pipedrive"]["native_check"]["risk"] == "CLEAR"


def test_v100_churn_classifier_and_agency_portability():
    from app import arbitrage

    daily = arbitrage.classify_churn_profile("Workflow Data Format Actions", "Clean and standardize incoming phone numbers daily.")
    one_off = arbitrage.classify_churn_profile("Portal Migration Suite", "One-time HubSpot portal migrator and bulk property upload.")
    assert daily["profile"] == "DAILY_RECURRING" and daily["mult"] > 1.0
    assert one_off["profile"] == "ONE_TIME_CHURN_TRAP" and one_off["mult"] < 1.0
    assert "scheduled" in one_off["pivot_tip"].lower()

    ap_good = arbitrage.assess_agency_and_portability("Portal Audit System", "Automated workflow audits across client portals.", ["crm_audit"])
    ap_lock = arbitrage.assess_agency_and_portability("Show Line Items Association", "Reveal HubSpot line items association labels.", ["line_item"])
    assert ap_good["agency_multiplier"] is True and ap_good["three_crm_portable"] is True
    assert ap_lock["three_crm_portable"] is False


def test_v100_wounded_incumbents_filters_external_saas_and_ranks_broken_utilities():
    from app import arbitrage

    zoho = [
        {"id": "z1", "store": "zoho", "title": "Shopify for Zoho CRM", "tagline": "Sync Shopify orders.", "category": "Sales", "company": "shopify", "rating": 2.1, "num_ratings": 70, "pricing": "Free", "url": "https://z/1"},
        {"id": "z2", "store": "zoho", "title": "Commission Management", "tagline": "Automatically calculate sales commissions in Zoho CRM.", "category": "Sales", "company": "zoho-corporation", "rating": 1.95, "num_ratings": 22, "pricing": "Free", "url": "https://z/2"},
        {"id": "z3", "store": "zoho", "title": "Data Formatter for Zoho CRM", "tagline": "Format phone numbers and clean CRM fields.", "category": "Productivity", "company": "indie", "rating": 1.50, "num_ratings": 4, "pricing": "Free", "published_date": "2025-05-01", "url": "https://z/3"},
        {"id": "z4", "store": "zoho", "title": "Checklist For Zoho CRM", "tagline": "Deal stage checklist inside Zoho CRM.", "category": "Productivity", "company": "zoho-corporation", "rating": 2.81, "num_ratings": 16, "pricing": "Free", "url": "https://z/4"},
        {"id": "z5", "store": "zoho", "title": "Bulk Delete Attachments for Zoho CRM", "tagline": "Bulk delete CRM attachments to save storage.", "category": "Productivity", "company": "indie2", "rating": 1.00, "num_ratings": 4, "pricing": "Paid", "url": "https://z/5"},
    ]
    pipedrive = [
        {"id": "p1", "store": "pipedrive", "title": "QuickBooks", "tagline": "Sync accounting invoices.", "category": "Accounting", "company": "Intuit", "rating": 3.5, "num_ratings": 360, "url": "https://p/1"},
    ]
    out = arbitrage.find_wounded_incumbents(zoho, pipedrive, target_store="both")
    titles = [w["title"] for w in out]
    assert "Shopify for Zoho CRM" not in titles
    assert "QuickBooks" not in titles
    assert "Commission Management" in titles
    assert "Bulk Delete Attachments for Zoho CRM" in titles
    by_t = {w["title"]: w for w in out}
    assert by_t["Bulk Delete Attachments for Zoho CRM"]["is_paid_incumbent"] is True
    assert by_t["Commission Management"]["is_paid_incumbent"] is False


def test_v100_api_arbitrage_and_live_verify_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.adapters import zoho_pipedrive

    async def fake_verify(q, limit=6):
        return {
            "query": q,
            "kb_articles": [{"title": "Formatting Phone numbers using Deluge", "url": "https://help.zoho.com/kb/1", "summary": "Use Deluge code."}],
            "community_threads": [{"title": "How to change the format for phone numbers?", "url": "https://help.zoho.com/comm/1", "comments": 64, "likes": 37, "views": 9000, "created": "2018-01-01", "type": "QUESTION", "workaround_cue": True, "snippet": "7 years waiting"}],
        }

    async def fake_kb(**_kw):
        return [{"slug": "how-can-i-duplicate-a-deal", "title": "How can i duplicate a deal", "url": "https://support.pipedrive.com/en/article/how-can-i-duplicate-a-deal"}]

    monkeypatch.setattr(zoho_pipedrive, "search_zoho_kb_and_community", fake_verify)
    monkeypatch.setattr(zoho_pipedrive, "fetch_pipedrive_kb_articles", fake_kb)

    client = TestClient(main.app)
    r = client.get("/api/arbitrage/verify", params={"query": "duplicate deal", "store": "pipedrive"})
    assert r.status_code == 200
    body = r.json()
    assert len(body["zoho_community"]) == 1 and body["zoho_community"][0]["comments"] == 64
    assert len(body["pipedrive_kb"]) == 1 and "duplicate-a-deal" in body["pipedrive_kb"][0]["slug"]


def test_v101_red_team_pricing_bundle_and_pipedrive_sdk_gates():
    from app import arbitrage

    hs = [
        {"slug": "howly", "name": "Howly | Portal Audits", "vendor": "Howly", "description": "Map and audit HubSpot workflows read-only.", "installs": 247, "workflowActions": [], "builtByHubSpot": False, "url": "https://hs/howly"},
        {"slug": "split-free", "name": "Split Test Automation", "vendor": "Seventh Sense", "description": "Run A/B split tests natively in HubSpot workflows.", "installs": 805, "workflowActions": ["Split 2", "Split 3"], "builtByHubSpot": False, "url": "https://hs/split"},
        {"slug": "ig1", "name": "Workflow Data Format Actions", "vendor": "Integration Glue", "description": "Clean and format phone numbers in HubSpot workflows.", "installs": 551, "workflowActions": ["Format"], "builtByHubSpot": False, "url": "https://hs/ig1"},
        {"slug": "ig2", "name": "Workflow Generate Code Actions", "vendor": "Integration Glue", "description": "Generate QR codes in HubSpot workflows.", "installs": 371, "workflowActions": ["QR"], "builtByHubSpot": False, "url": "https://hs/ig2"},
        {"slug": "ig3", "name": "Workflow Associations Manager", "vendor": "Integration Glue", "description": "Manage HubSpot association labels in workflows.", "installs": 600, "workflowActions": ["Assoc"], "builtByHubSpot": False, "url": "https://hs/ig3"},
        {"slug": "ig4", "name": "Workflow Calculation Actions", "vendor": "Integration Glue", "description": "Calculate date formulas in HubSpot workflows.", "installs": 570, "workflowActions": ["Calc"], "builtByHubSpot": False, "url": "https://hs/ig4"},
    ]
    hs_pricing = {
        "howly": {"tier": "FREEMIUM_PAID", "label": "$99–$399/mo", "has_free": True, "min_monthly_usd": 99.0, "max_monthly_usd": 399.0, "one_time_usd": None, "has_agency_pricing": True},
        "split-free": {"tier": "FREE_ONLY", "label": "FREE ONLY", "has_free": True, "min_monthly_usd": None, "max_monthly_usd": None, "one_time_usd": None, "has_agency_pricing": False},
        "ig1": {"tier": "FREEMIUM_PAID", "label": "$19–$499/mo", "has_free": True, "min_monthly_usd": 19.0, "max_monthly_usd": 499.0, "one_time_usd": None, "has_agency_pricing": True},
        "ig2": {"tier": "FREEMIUM_PAID", "label": "$19–$499/mo", "has_free": True, "min_monthly_usd": 19.0, "max_monthly_usd": 499.0, "one_time_usd": None, "has_agency_pricing": True},
        "ig3": {"tier": "FREEMIUM_PAID", "label": "$19–$499/mo", "has_free": True, "min_monthly_usd": 19.0, "max_monthly_usd": 499.0, "one_time_usd": None, "has_agency_pricing": True},
        "ig4": {"tier": "FREEMIUM_PAID", "label": "$19–$499/mo", "has_free": True, "min_monthly_usd": 19.0, "max_monthly_usd": 499.0, "one_time_usd": None, "has_agency_pricing": True},
    }
    res = arbitrage.find_crm_arbitrage(hs, [], [], target_store="both", hs_pricing=hs_pricing, show_free_bundles=False)
    assert len(res["gaps"]) == 1
    assert res["gaps"][0]["workflow_title"] == "Howly | Portal Audits"
    assert res["gaps"][0]["hubspot_pricing"]["tier"] == "HIGH_ARPU_PAID"
    assert res["gaps"][0]["pipedrive_sdk"]["feasible"] is True
    assert res["summary"]["free_bundles_hidden"] == 5

    res_all = arbitrage.find_crm_arbitrage(hs, [], [], target_store="both", hs_pricing=hs_pricing, show_free_bundles=True)
    by_t = {g["workflow_title"]: g for g in res_all["gaps"]}
    assert by_t["Split Test Automation"]["hubspot_pricing"]["is_free_only"] is True
    assert by_t["Split Test Automation"]["pipedrive_sdk"]["feasible"] is False
    assert by_t["Split Test Automation"]["three_crm_portable"] is False
    assert by_t["Workflow Data Format Actions"]["bundle_risk"]["is_bundle_piece"] is True
    assert res_all["gaps"][0]["workflow_title"] == "Howly | Portal Audits"






