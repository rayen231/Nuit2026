"""Provider error classification -> recovery hints (ported idea from Hermes error_classifier).

The retry loop reads these hints and never re-matches error strings itself.
"""
import asyncio
import concurrent.futures
import random
import re
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from enum import StrEnum


class Reason(StrEnum):
    auth = "auth"
    billing = "billing"  # daily/monthly quota: waiting won't help -> fall back now
    rate_limit = "rate_limit"
    overloaded = "overloaded"
    server_error = "server_error"
    timeout = "timeout"
    context_overflow = "context_overflow"
    model_not_found = "model_not_found"
    content_policy = "content_policy"
    format_error = "format_error"
    cancelled = "cancelled"
    unknown = "unknown"


@dataclass
class ClassifiedError:
    reason: Reason
    retryable: bool
    should_fallback: bool
    should_compress: bool = False
    retry_after: float | None = None
    message: str = ""


_QUOTA = ("per day", "daily", "perday", "billing", "exceeded your current quota", "quota exceeded for",
          "insufficient_quota", "credit")
_OVERFLOW = ("context length", "context_length", "maximum context", "too long", "token limit",
             "input token count", "exceeds the maximum", "reduce the length", "request too large")
_RETRY_TEXT = [
    re.compile(r"retry (?:in|after) ([\d.]+)\s*s", re.IGNORECASE),
    re.compile(r"try again in (?:(\d+)m)?\s*([\d.]+)s", re.IGNORECASE),
    re.compile(r"retrydelay['\"]?\s*[:=]\s*['\"]?([\d.]+)s", re.IGNORECASE),
    re.compile(r"quotaresetdelay['\"]?\s*[:=]\s*['\"]?([\d.]+)s", re.IGNORECASE),
]


def parse_retry_after(text: str, headers: dict | None = None) -> float | None:
    if headers:
        raw = next((v for k, v in headers.items() if str(k).lower() == "retry-after"), None)
        if raw is not None:
            try:
                return max(float(raw), 0.0)
            except (TypeError, ValueError):
                try:
                    from datetime import UTC, datetime

                    return max((parsedate_to_datetime(str(raw)) - datetime.now(UTC)).total_seconds(), 0.0)
                except (TypeError, ValueError):
                    pass
    for rx in _RETRY_TEXT:
        if m := rx.search(text):
            groups = [g for g in m.groups() if g is not None]
            if len(groups) == 2:
                return int(groups[0]) * 60 + float(groups[1])
            return float(groups[0])
    return None


def _status(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "http_status"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    resp = getattr(exc, "response", None)
    v = getattr(resp, "status_code", None)
    return v if isinstance(v, int) else None


def _headers(exc: BaseException) -> dict | None:
    resp = getattr(exc, "response", None)
    h = getattr(resp, "headers", None)
    return dict(h) if h else None


def classify_error(exc: BaseException) -> ClassifiedError:
    if isinstance(exc, asyncio.CancelledError | concurrent.futures.CancelledError):
        return ClassifiedError(Reason.cancelled, False, False, message="cancelled")
    msg = f"{type(exc).__name__}: {exc}"
    low = msg.lower()
    status = _status(exc)
    retry_after = parse_retry_after(msg, _headers(exc))

    if any(p in low for p in _OVERFLOW) or status == 413:
        return ClassifiedError(Reason.context_overflow, False, False, True, message=msg)
    if ("tool call validation failed" in low or "failed to call a function" in low
            or "tool_use_failed" in low):  # model produced a malformed/unknown tool call (e.g. 'json')
        return ClassifiedError(Reason.format_error, False, False, message=msg)
    if status == 429 or "rate limit" in low or "resource_exhausted" in low or "resource exhausted" in low:
        if any(p in low for p in _QUOTA) and retry_after is None:
            return ClassifiedError(Reason.billing, False, True, message=msg)
        return ClassifiedError(Reason.rate_limit, True, True, retry_after=retry_after, message=msg)
    if status in (401, 403) or "api key" in low or "api_key" in low or "unauthorized" in low:
        return ClassifiedError(Reason.auth, False, True, message=msg)
    if status == 404 or "model not found" in low or "model_not_found" in low:
        return ClassifiedError(Reason.model_not_found, False, True, message=msg)
    if status in (503, 529) or "overloaded" in low or "unavailable" in low:
        return ClassifiedError(Reason.overloaded, True, True, retry_after=retry_after, message=msg)
    if status is not None and 500 <= status < 600:
        return ClassifiedError(Reason.server_error, True, True, retry_after=retry_after, message=msg)
    if isinstance(exc, TimeoutError) or "timed out" in low or "timeout" in low:
        return ClassifiedError(Reason.timeout, True, True, message=msg)
    if "safety" in low or "content policy" in low or "blocked" in low:
        return ClassifiedError(Reason.content_policy, False, True, message=msg)
    if status == 400:
        return ClassifiedError(Reason.format_error, False, False, message=msg)
    if isinstance(exc, ConnectionError):
        return ClassifiedError(Reason.timeout, True, True, message=msg)
    return ClassifiedError(Reason.unknown, False, True, message=msg)


def jittered_backoff(attempt: int, base: float = 2.0, cap: float = 60.0, rng=random) -> float:
    """min(base*2^(n-1), cap) + up to 50% jitter."""
    delay = min(base * 2 ** (attempt - 1), cap)
    return delay + rng.uniform(0, 0.5 * delay)
