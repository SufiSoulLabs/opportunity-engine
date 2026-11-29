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


def test_abandoned_leader_is_displaceable_and_ranks_above_saturated():
    open_niche = _niche([wp("old", 5e5, 4.5, 300, 900), wp("meh", 1e5, 3.2, 80, 30), wp("tiny", 3e4, 5, 3, 10)], 1)
    assert open_niche.passed
    assert open_niche.metrics["underserved_share"] > 0.8
    sat = _niche([wp(f"q{i}", 2e5, 4.9, 500, 5) for i in range(3)] + [wp("x", 1e4, 3.0, 50, 5)], 2)
    ev.simulate([open_niche, sat], "wordpress")
    assert open_niche.ev["rank"] == 1


def test_ev_is_multiplicative_and_ordered():
    a = _niche([wp("a1", 1e6, 3.0, 100, 400), wp("a2", 2e5, 3.1, 100, 400), wp("a3", 1e5, 3.5, 100, 30)], 1)
    b = _niche([wp("b1", 1e5, 3.0, 100, 400), wp("b2", 2e4, 3.1, 100, 400), wp("b3", 1e4, 3.5, 100, 30)], 2)
    ev.simulate([a, b], "wordpress")
    assert a.ev["mrr_p10"] < a.ev["mrr_p25"] < a.ev["mrr_p50"] < a.ev["mrr_p90"]
    # Same structure, 10x demand -> ~10x EV (multiplicative model)
    assert 6 < a.ev["mrr_p50"] / b.ev["mrr_p50"] < 15
    assert a.ev["top_k_stability"] == pytest.approx(1.0)


def test_platform_risk_word_boundaries():
    n = Niche(0, "email", ["email", "maintenance"], [wp("email-plugin", 1e5, 4, 20, 5)])
    level, _ = metrics.platform_risk(n, "wordpress")
    assert level == "LOW"  # "ai" must not match inside "email"/"maintenance"
    n2 = Niche(0, "sitemap", ["xml sitemap"], [wp("s", 1e5, 4, 20, 5)])
    assert metrics.platform_risk(n2, "wordpress")[0] == "HIGH"
