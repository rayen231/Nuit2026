import asyncio

import pytest

from app.llm.errors import Reason, classify_error, jittered_backoff, parse_retry_after


class HttpErr(Exception):
    def __init__(self, msg, status=None, headers=None):
        super().__init__(msg)
        self.status_code = status
        if headers is not None:
            self.response = type("R", (), {"headers": headers, "status_code": status})()


def test_rate_limit_with_reset_hint_retries_and_parses_delay():
    c = classify_error(HttpErr("429 RESOURCE_EXHAUSTED. Please retry in 33.4s", 429))
    assert c.reason == Reason.rate_limit and c.retryable and c.retry_after == pytest.approx(33.4)


def test_daily_quota_429_is_billing_fallback_now():
    c = classify_error(HttpErr("You exceeded your current quota, requests per day limit", 429))
    assert c.reason == Reason.billing and not c.retryable and c.should_fallback


def test_retry_after_header_and_text_formats():
    assert parse_retry_after("", {"Retry-After": "7"}) == 7
    assert parse_retry_after("Please try again in 6m0s") == 360
    assert parse_retry_after("{'retryDelay': '21s'}") == 21


@pytest.mark.parametrize("msg,status,reason", [
    ("Invalid API key", 401, Reason.auth),
    ("model not found", 404, Reason.model_not_found),
    ("The model is overloaded", 503, Reason.overloaded),
    ("Internal error", 500, Reason.server_error),
    ("Request timed out", None, Reason.timeout),
    ("This model's maximum context length is 8192 tokens", 400, Reason.context_overflow),
    ("blocked by safety settings", None, Reason.content_policy),
    ("bad request", 400, Reason.format_error),
    ("???", None, Reason.unknown),
])
def test_reasons(msg, status, reason):
    assert classify_error(HttpErr(msg, status)).reason == reason


def test_cancellation_never_retried():
    c = classify_error(asyncio.CancelledError())
    assert c.reason == Reason.cancelled and not c.retryable and not c.should_fallback


def test_backoff_grows_capped_with_jitter():
    a, b = jittered_backoff(1), jittered_backoff(10)
    assert 2 <= a <= 3 and 60 <= b <= 90


def test_malformed_tool_call_is_format_error_not_fallback():
    c = classify_error(HttpErr("APIError: Tool call validation failed: attempted to call tool 'json' which was not in request.tools", 400))
    assert c.reason == Reason.format_error and not c.should_fallback and not c.retryable
    assert classify_error(HttpErr("Failed to call a function. Please adjust your prompt.", 400)).reason == Reason.format_error
