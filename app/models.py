"""Normalized data structures shared by every platform adapter."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional


@dataclass
class Listing:
    """One product/tool/plugin on a marketplace, normalized across platforms.

    `demand` is the platform's best *measured* demand proxy:
      - wordpress.org: active installs (stock)
      - Apify Store:   unique users in the last 30 days (flow)
    """

    platform: str
    id: str
    title: str
    text: str  # title + description + tags, used for niche clustering
    url: str
    author: str
    demand: float
    rating: Optional[float]  # 0-5 stars, None when unrated
    num_ratings: int
    last_updated: Optional[datetime] = None
    added: Optional[datetime] = None
    # Platform-specific raw signals (support threads, 7/30/90d users, notice, ...)
    extra: dict[str, Any] = field(default_factory=dict)
    # Set by metrics.classify_listing: "quality" | "unproven" | "weak" | "abandoned"
    status: str = "unproven"
    # Listing-level momentum index (1.0 == platform median), when measurable
    momentum: Optional[float] = None


@dataclass
class Niche:
    id: int
    label: str
    keywords: list[str]
    listings: list[Listing]
    cohesion: float = 1.0  # mean cosine similarity of members to the cluster centroid
    metrics: dict[str, Any] = field(default_factory=dict)
    gates_failed: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    ev: dict[str, Any] = field(default_factory=dict)
    unmet_needs: dict[str, Any] = field(default_factory=dict)
    playbook: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.gates_failed
