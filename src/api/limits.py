"""
Usage limits for a public demo.

Every audit, chat and SDS request spends Gemini and Tavily quota on the owner's
keys, so requests are capped per visitor per minute and across all visitors per
day. With Redis configured (KV_REST_API_URL and KV_REST_API_TOKEN, as provided by
Upstash) the counts are shared by all instances. Without it they live in memory,
so each instance counts separately and a restart resets them.
"""

import os
import time
from collections import defaultdict, deque

import httpx
from fastapi import HTTPException, Request

from src.core.logger import logger

PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "6"))
PER_DAY = int(os.getenv("DAILY_REQUEST_LIMIT", "150"))

_recent: dict[str, deque] = defaultdict(deque)
_day = {"date": "", "count": 0}


def _shared_counts(visitor: str) -> tuple[int, int] | None:
    """Count this request in Redis. Returns (visitor this minute, everyone today)."""
    url, token = os.getenv("KV_REST_API_URL"), os.getenv("KV_REST_API_TOKEN")
    if not url or not token:
        return None
    now = time.gmtime()
    minute_key = f"chemshield:ip:{visitor}:{time.strftime('%Y%m%d%H%M', now)}"
    day_key = f"chemshield:day:{time.strftime('%Y%m%d', now)}"
    try:
        res = httpx.post(f"{url}/pipeline", headers={"Authorization": f"Bearer {token}"}, timeout=3,
                         json=[["INCR", minute_key], ["EXPIRE", minute_key, 120],
                               ["INCR", day_key], ["EXPIRE", day_key, 172800]])
        res.raise_for_status()
        replies = res.json()
        return int(replies[0]["result"]), int(replies[2]["result"])
    except Exception as e:
        logger.warning(f"Shared usage limit unavailable ({type(e).__name__}); using local counts.")
        return None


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

    shared = _shared_counts(visitor)
    if shared:
        if shared[1] > PER_DAY:
            raise HTTPException(429, "This demo has reached its daily limit. Please try again tomorrow.")
        if shared[0] > PER_MINUTE:
            raise HTTPException(429, "Too many requests. Please wait a minute and try again.")
        return

    now = time.monotonic()
    hits = _recent[visitor]
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= PER_MINUTE:
        raise HTTPException(429, "Too many requests. Please wait a minute and try again.")

    hits.append(now)
    _day["count"] += 1
