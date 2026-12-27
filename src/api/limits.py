"""
Usage limits for a public demo.

Every audit, chat and SDS request spends Gemini and Tavily quota on the owner's
keys, so requests are capped per visitor per minute and across all visitors per
day. Counts live in memory: run a single instance, and a restart resets them.
"""

import os
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "6"))
PER_DAY = int(os.getenv("DAILY_REQUEST_LIMIT", "150"))

_recent: dict[str, deque] = defaultdict(deque)
_day = {"date": "", "count": 0}


def enforce_usage_limit(request: Request) -> None:
    """FastAPI dependency: raise 429 when a visitor or the whole demo is over its limit."""
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if _day["date"] != today:
        _day.update(date=today, count=0)
        _recent.clear()
    if _day["count"] >= PER_DAY:
        raise HTTPException(429, "This demo has reached its daily limit. Please try again tomorrow.")

    # The header can be forged, so the daily cap above is the hard limit on spend.
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    visitor = forwarded or (request.client.host if request.client else "unknown")

    now = time.monotonic()
    hits = _recent[visitor]
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= PER_MINUTE:
        raise HTTPException(429, "Too many requests. Please wait a minute and try again.")

    hits.append(now)
    _day["count"] += 1
