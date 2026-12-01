"""Single source of 'now' for the engine, so the time-travel test can freeze it at a past date.

Everything that computes ages (listing age, days since update, entrant windows) must call
clock.now() instead of datetime.now(). In normal runs it is the real UTC time.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

_FROZEN: Optional[datetime] = None


def now() -> datetime:
    return _FROZEN or datetime.now(timezone.utc)


def is_frozen() -> bool:
    return _FROZEN is not None


@contextmanager
def frozen(at: datetime):
    """with clock.frozen(datetime(2024, 11, 15, tzinfo=timezone.utc)): ... run the engine 'as of' then."""
    global _FROZEN
    prev, _FROZEN = _FROZEN, at
    try:
        yield
    finally:
        _FROZEN = prev
