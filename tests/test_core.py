"""Offline unit tests for the deterministic core (no network)."""
from datetime import datetime, timedelta, timezone

import pytest

from app import config, ev, metrics
from app.models import Listing, Niche
from app.router import UnsupportedURL, route

NOW = datetime.now(timezone.utc)


def wp(id, installs, rating, n, days_ago, r12=(0, 0)):
    return Listing("wordpress", id, id, id, f"https://wordpress.org/plugins/{id}/", "a", installs, rating, n,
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


def test_saturated_niche_is_gated():
    n = _niche([wp(f"q{i}", 1e6, 4.8, 500, 5) for i in range(4)])
    assert any("Saturated" in g for g in n.gates_failed)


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
