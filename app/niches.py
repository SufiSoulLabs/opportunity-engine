"""Group listings into niches (the unit of opportunity) with TF-IDF + k-means."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

from . import config
from .models import Listing, Niche

# Words that appear everywhere on a platform and carry no niche information.
PLATFORM_STOP = {
    "wordpress": {"plugin", "plugins", "wordpress", "wp", "website", "site", "sites", "easy", "simple",
                  "free", "best", "powerful", "lightweight", "add", "adds", "allows", "use", "using",
                  "pro", "lite", "page", "pages", "post", "posts", "new", "make", "help", "helps",
                  "create", "custom", "fast", "just", "way", "ultimate", "advanced", "features", "tool",
                  "tools", "manage", "management", "support", "integration", "solution", "s", "ai"},
    "apify": {"scraper", "scrape", "scraping", "data", "extract", "extractor", "extracts", "api",
              "actor", "apify", "tool", "fast", "get", "results", "use", "using", "easy", "free",
              "automatically", "export", "json", "csv", "excel", "info", "information", "details",
              "simple", "unofficial", "public", "best", "s", "pay", "cheap", "lightweight", "crawler",
              "crawl", "full", "real", "time", "including", "pro", "advanced", "powerful", "search",
              "integrate", "integrations", "integration", "runs", "run", "monitor", "schedule", "via",
              "download", "formats", "format", "platform", "dataset", "output", "input", "url", "urls",
              "web", "page", "pages", "website", "websites", "online", "list", "lists", "scraped",
              "structured", "fields", "quickly", "instantly", "bulk", "proxy", "proxies", "login",
              "no", "need", "without", "tools", "monitoring", "automate", "automation"},
    "atlassian": {"jira", "confluence", "atlassian", "cloud", "app", "apps", "plugin", "plugins",
                  "addon", "add", "tool", "tools", "team", "teams", "easy", "simple", "free",
                  "pro", "plus", "manage", "management", "create", "use", "using", "data", "work",
                  "projects", "project", "issues", "issue", "pages", "page", "content", "easily",
                  "powerful", "custom", "s", "help", "helps", "better", "fast", "new", "solution"},
}


@dataclass
class NicheModel:
    """The fitted text model, reused to assign out-of-sample listings to niches."""
    vec: Optional[TfidfVectorizer]
    km: Optional[KMeans]
    cohesion: dict[int, float]
    merge_map: dict[int, int] | None = None

    def assign(self, listings: list[Listing], min_ratio: float = 0.6) -> list[Optional[int]]:
        """Niche id per listing, or None if it isn't similar enough to any niche.

        A listing is kept only if its cosine similarity to the assigned centroid is at
        least `min_ratio` x that niche's mean member similarity (its cohesion).
        """
        if self.vec is None or not listings:
            return [0 for _ in listings]
        X = self.vec.transform([l.text.lower() for l in listings])
        labels = self.km.predict(X)
        C = self.km.cluster_centers_
        norms = np.linalg.norm(C, axis=1)
        norms[norms == 0] = 1.0
        mmap = self.merge_map or {}
        out: list[Optional[int]] = []
        for s in range(0, X.shape[0], 5000):
            S = np.asarray(X[s:s + 5000] @ C.T) / norms[None, :]
            lab = labels[s:s + 5000]
            sims = S[np.arange(len(lab)), lab]
            for c, sim in zip(lab, sims):
                cid = mmap.get(int(c), int(c))
                out.append(cid if sim > 0 and sim >= min_ratio * self.cohesion.get(cid, 1.0) else None)
        return out


def _top_keywords(centroid: np.ndarray, terms: np.ndarray, limit: int = 6) -> list[str]:
    kws: list[str] = []
    for t in terms[centroid.argsort()[::-1]]:
        words = set(t.split())
        if any(words <= set(k_.split()) or set(k_.split()) <= words for k_ in kws):
            continue
        kws.append(t)
        if len(kws) == limit:
            break
    return kws


def build_niches(listings: list[Listing], platform: str, seed: int = 0,
                 extra_stop: set[str] | None = None) -> tuple[list[Niche], NicheModel]:
    n = len(listings)
    if n < 6:
        return [Niche(0, "all listings", [], listings)], NicheModel(None, None, {0: 1.0}, {})
    stop = list(ENGLISH_STOP_WORDS | PLATFORM_STOP.get(platform, set()) | (extra_stop or set()))
    vec = TfidfVectorizer(stop_words=stop, ngram_range=(1, 2), min_df=2, max_df=0.25,
                          sublinear_tf=True, token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z0-9\-]+\b")
    X = vec.fit_transform([l.text.lower() for l in listings])
    k = int(np.clip(round(n / config.LISTINGS_PER_NICHE), config.MIN_NICHES, config.MAX_NICHES))
    k = min(k, n // 2)
    km = KMeans(n_clusters=k, n_init=4, random_state=seed)
    labels = km.fit_predict(X)
    terms = np.array(vec.get_feature_names_out())

    # Initial clusters + keywords for Phase 1.3 duplicate-segment collapse
    raw_ids = [c for c in range(k) if np.any(labels == c)]
    raw_kws = {c: _top_keywords(km.cluster_centers_[c], terms, 6) for c in raw_ids}
    C = km.cluster_centers_
    cnorms = np.linalg.norm(C, axis=1)
    cnorms[cnorms == 0] = 1.0

    # Union-find: merge clusters sharing >= MERGE_KEYWORD_OVERLAP label words (Szymkiewicz-Simpson)
    # or TF-IDF centroid cosine >= MERGE_CENTROID_COSINE (prevents split duplicate niches like 2x "test · testing · qa").
    parent = {c: c for c in raw_ids}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i_idx, a in enumerate(raw_ids):
        wa = set(" ".join(raw_kws[a][:3]).split())
        for b in raw_ids[i_idx + 1:]:
            wb = set(" ".join(raw_kws[b][:3]).split())
            overlap = (len(wa & wb) / min(len(wa), len(wb))) if (wa and wb) else 0.0
            cos = float((C[a] @ C[b]) / (cnorms[a] * cnorms[b]))
            if overlap >= config.MERGE_KEYWORD_OVERLAP or cos >= config.MERGE_CENTROID_COSINE:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)

    groups: dict[int, list[int]] = {}
    for c in raw_ids:
        groups.setdefault(find(c), []).append(c)

    niches: list[Niche] = []
    merge_map: dict[int, int] = {}
    for new_id, (_, cids) in enumerate(sorted(groups.items())):
        for c in cids:
            merge_map[c] = new_id
        idx = np.where(np.isin(labels, cids))[0]
        members = [listings[i] for i in idx]
        centroid = np.asarray(X[idx].mean(axis=0)).ravel()
        cn = float(np.linalg.norm(centroid)) or 1.0
        cohesion = float(np.mean(X[idx] @ centroid) / cn)
        kws = _top_keywords(centroid, terms, 6)
        label = " · ".join(kws[:3])
        niches.append(Niche(id=new_id, label=label, keywords=kws, listings=members, cohesion=cohesion))
    return niches, NicheModel(vec, km, {n_.id: n_.cohesion for n_ in niches}, merge_map)
