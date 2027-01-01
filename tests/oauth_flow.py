"""Drives the OAuth sign-in the way Claude does, for the connected-app tests."""

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

from httpx import AsyncClient, Response

from habit_tracker.connector.oauth import CLAUDE_CALLBACK

VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .decode()
    .rstrip("=")
)


def query(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


async def register(client: AsyncClient, redirect_uri=CLAUDE_CALLBACK) -> Response:
    return await client.post(
        "/register",
        json={
            "client_name": "Claude",
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
        },
    )


async def authorize(client: AsyncClient, client_id: str, **extra) -> Response:
    params = {
        "client_id": client_id,
        "redirect_uri": CLAUDE_CALLBACK,
        "response_type": "code",
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "xyz",
        **extra,
    }
    return await client.get("/authorize", params=params)


async def start_request(client: AsyncClient) -> tuple[str, str]:
    """Register and authorize; returns (client id, request id)."""
    client_id = (await register(client)).json()["client_id"]
    response = await authorize(client, client_id)
    return client_id, query(response.headers["location"])["request"]


async def exchange(client: AsyncClient, client_id: str, code: str, **extra) -> Response:
    return await client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CLAUDE_CALLBACK,
            "code_verifier": VERIFIER,
            **extra,
        },
    )


async def refresh(client: AsyncClient, client_id: str, token: str) -> Response:
    return await client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": token,
        },
    )


async def connect(client: AsyncClient, profile_ids: list[int]) -> tuple[str, dict]:
    """The whole sign-in, as the logged-in user; returns (client id, tokens)."""
    client_id, request_id = await start_request(client)
    answer = await client.post(
        f"/connected-apps/requests/{request_id}/approve",
        json={"profile_ids": profile_ids},
    )
    code = query(answer.json()["redirect_url"])["code"]
    return client_id, (await exchange(client, client_id, code)).json()
