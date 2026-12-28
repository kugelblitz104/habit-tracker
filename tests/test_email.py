"""Outbound email: the request sent to Resend, and the offline fallback."""

import json

import httpx
import pytest

from habit_tracker.core import email


@pytest.fixture
def resend(monkeypatch):
    """Route send_email's HTTP client to a stub; returns (requests, status)."""
    requests: list[httpx.Request] = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status["code"], json={"id": "abc"}, request=request)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        email.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setattr(email.settings, "email_from", "App <noreply@example.com>")
    return requests, status


async def test_sends_through_resend(resend, monkeypatch):
    requests, _ = resend
    monkeypatch.setattr(email.settings, "resend_api_key", "test-key")

    await email.send_email("a@example.com", "Hi", "Body")

    (request,) = requests
    assert str(request.url) == "https://api.resend.com/emails"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert request.headers["User-Agent"]  # Resend rejects requests without one
    assert json.loads(request.content) == {
        "from": "App <noreply@example.com>",
        "to": ["a@example.com"],
        "subject": "Hi",
        "text": "Body",
    }


async def test_rejected_send_raises(resend, monkeypatch):
    _, status = resend
    status["code"] = 403
    monkeypatch.setattr(email.settings, "resend_api_key", "test-key")

    with pytest.raises(httpx.HTTPStatusError):
        await email.send_email("a@example.com", "Hi", "Body")


async def test_without_a_key_nothing_is_sent(resend, monkeypatch):
    requests, _ = resend
    monkeypatch.setattr(email.settings, "resend_api_key", "")

    await email.send_email("a@example.com", "Hi", "Body")

    assert requests == []
