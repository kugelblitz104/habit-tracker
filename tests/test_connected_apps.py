"""Connecting an app such as Claude: OAuth sign-in, approval and disconnecting."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from habit_tracker.connector import oauth
from habit_tracker.connector.oauth import CLAUDE_CALLBACK, provider
from habit_tracker.core.clock import utc_now
from habit_tracker.core.config import Settings
from habit_tracker.schemas.db_models import AppConnection, AppRequest, OAuthClient
from tests.factories import AdminUserFactory, ProfileFactory, UserFactory
from tests.oauth_flow import (
    authorize,
    connect,
    exchange,
    query,
    refresh,
    register,
    start_request,
)

pytestmark = pytest.mark.usefixtures("connector_db")


@pytest.fixture
async def profile(client, db_session, login_as):
    """A profile whose owner is logged in on `client`."""
    user = UserFactory()
    profile = ProfileFactory(user=user)
    await db_session.commit()
    await login_as(user)
    return profile


async def _count(db_session, model) -> int:
    return await db_session.scalar(select(func.count()).select_from(model))


class TestMetadata:
    async def test_server_metadata_has_what_claude_needs(self, client):
        response = await client.get("/.well-known/oauth-authorization-server")
        assert response.status_code == 200
        data = response.json()
        assert data["issuer"].rstrip("/") == "http://localhost:8080"
        assert data["code_challenge_methods_supported"] == ["S256"]
        assert "none" in data["token_endpoint_auth_methods_supported"]
        assert data["registration_endpoint"] == "http://localhost:8080/register"

    @pytest.mark.parametrize(
        ("env", "expected"),
        [
            ({}, "http://localhost:8080"),
            ({"railway_public_domain": "a.up.railway.app"}, "https://a.up.railway.app"),
            (
                {"api_url": "https://api.test/", "railway_public_domain": "a.test"},
                "https://api.test",
            ),
        ],
    )
    def test_public_api_url(self, env, expected):
        values = {"api_url": "", "railway_public_domain": "", **env}
        assert Settings(secret_key="x", **values).public_api_url == expected

    def test_web_url_comes_from_the_reset_page(self):
        reset_url = "https://ergosphere.app/reset-password"
        settings = Settings(secret_key="x", reset_url_base=reset_url)
        assert settings.web_url == "https://ergosphere.app"


class TestRegister:
    @pytest.mark.parametrize(
        "uri",
        [
            CLAUDE_CALLBACK,
            "http://localhost:3118/callback",
            "http://127.0.0.1:9000/callback",
        ],
    )
    async def test_claude_may_register(self, client, uri):
        assert (await register(client, uri)).status_code == 201

    @pytest.mark.parametrize(
        "uri",
        [
            "https://evil.example/callback",
            "https://claude.ai.evil.example/api/mcp/auth_callback",
            "https://claude.ai/somewhere-else",
            "https://localhost@evil.example/callback",
            "http://localhost.evil.example/callback",
        ],
    )
    async def test_other_addresses_are_refused(self, client, db_session, uri):
        response = await register(client, uri)
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_redirect_uri"
        assert await _count(db_session, OAuthClient) == 0

    async def test_registration_is_rate_limited(self, client, monkeypatch):
        monkeypatch.setitem(
            oauth.rate_limit._hits,
            "oauth_register:127.0.0.1",
            oauth.rate_limit.deque([oauth.rate_limit.time.monotonic()] * 1000),
        )
        assert (await register(client)).status_code == 429

    async def test_old_unused_clients_are_deleted(self, client, db_session, profile):
        unused = (await register(client)).json()["client_id"]
        connected, _ = await connect(client, [profile.id])
        await db_session.execute(
            update(OAuthClient).values(last_used_date=utc_now() - timedelta(days=91))
        )
        await db_session.commit()

        await register(client)

        ids = set(await db_session.scalars(select(OAuthClient.id)))
        assert connected in ids
        assert unused not in ids


class TestAuthorize:
    async def test_sends_the_browser_to_the_approval_page(self, client):
        client_id = (await register(client)).json()["client_id"]
        response = await authorize(client, client_id)
        assert response.status_code == 302
        assert "/connect?request=" in response.headers["location"]

    async def test_wrong_resource_is_refused(self, client):
        client_id = (await register(client)).json()["client_id"]
        response = await authorize(client, client_id, resource="https://other.test/mcp")
        assert query(response.headers["location"])["error"] == "invalid_target"

    async def test_unregistered_redirect_is_not_followed(self, client):
        client_id = (await register(client)).json()["client_id"]
        response = await authorize(
            client, client_id, redirect_uri="http://localhost:1/other"
        )
        assert response.status_code == 400


class TestApproval:
    async def test_needs_a_signed_in_user(self, client):
        _, request_id = await start_request(client)
        url = f"/connected-apps/requests/{request_id}"
        assert (await client.get(url)).status_code == 401
        approval = await client.post(f"{url}/approve", json={"profile_ids": [1]})
        assert approval.status_code == 401

    async def test_shows_who_is_asking(self, client, profile):
        _, request_id = await start_request(client)
        response = await client.get(f"/connected-apps/requests/{request_id}")
        assert response.json()["app_name"] == "Claude"
        assert response.json()["redirect_host"] == "claude.ai"

    async def test_approving_returns_to_the_app_with_a_code(self, client, profile):
        _, request_id = await start_request(client)
        response = await client.post(
            f"/connected-apps/requests/{request_id}/approve",
            json={"profile_ids": [profile.id]},
        )
        url = response.json()["redirect_url"]
        assert url.startswith(CLAUDE_CALLBACK)
        assert query(url)["state"] == "xyz"
        assert query(url)["code"]

    async def test_denying_returns_an_error(self, client, db_session, profile):
        _, request_id = await start_request(client)
        response = await client.post(f"/connected-apps/requests/{request_id}/deny")
        answer = query(response.json()["redirect_url"])
        assert answer == {"error": "access_denied", "state": "xyz"}
        assert await _count(db_session, AppRequest) == 0

    async def test_can_only_be_answered_once(self, client, profile):
        _, request_id = await start_request(client)
        url = f"/connected-apps/requests/{request_id}/approve"
        body = {"profile_ids": [profile.id]}
        assert (await client.post(url, json=body)).status_code == 200
        assert (await client.post(url, json=body)).status_code == 404

    async def test_expired_request_is_refused(self, client, db_session, profile):
        _, request_id = await start_request(client)
        await db_session.execute(
            update(AppRequest).values(expires_date=utc_now() - timedelta(seconds=1))
        )
        await db_session.commit()
        response = await client.get(f"/connected-apps/requests/{request_id}")
        assert response.status_code == 404

    async def test_needs_at_least_one_profile(self, client, profile):
        _, request_id = await start_request(client)
        response = await client.post(
            f"/connected-apps/requests/{request_id}/approve", json={"profile_ids": []}
        )
        assert response.status_code == 422

    async def test_admin_cannot_share_someone_elses_profile(
        self, client, db_session, login_as
    ):
        admin = AdminUserFactory()
        foreign = ProfileFactory(user=UserFactory())
        await db_session.commit()
        await login_as(admin)
        _, request_id = await start_request(client)
        response = await client.post(
            f"/connected-apps/requests/{request_id}/approve",
            json={"profile_ids": [foreign.id]},
        )
        assert response.status_code == 404


class TestTokens:
    async def test_sign_in_gives_a_token_limited_to_the_profile(self, client, profile):
        _, tokens = await connect(client, [profile.id])
        token = await provider.load_access_token(tokens["access_token"])
        assert token is not None
        assert token.user_id == profile.user_id
        assert token.profile_ids == [profile.id]
        assert tokens["expires_in"] == 3600

    async def test_code_works_once(self, client, profile):
        client_id, request_id = await start_request(client)
        answer = await client.post(
            f"/connected-apps/requests/{request_id}/approve",
            json={"profile_ids": [profile.id]},
        )
        code = query(answer.json()["redirect_url"])["code"]
        assert (await exchange(client, client_id, code)).status_code == 200
        again = await exchange(client, client_id, code)
        assert again.status_code == 400
        assert again.json()["error"] == "invalid_grant"

    async def test_code_needs_the_right_verifier(self, client, db_session, profile):
        client_id, request_id = await start_request(client)
        answer = await client.post(
            f"/connected-apps/requests/{request_id}/approve",
            json={"profile_ids": [profile.id]},
        )
        code = query(answer.json()["redirect_url"])["code"]
        response = await exchange(client, client_id, code, code_verifier="w" * 64)
        assert response.json()["error"] == "invalid_grant"
        assert await _count(db_session, AppConnection) == 0

    async def test_code_belongs_to_one_client(self, client, profile):
        _, request_id = await start_request(client)
        answer = await client.post(
            f"/connected-apps/requests/{request_id}/approve",
            json={"profile_ids": [profile.id]},
        )
        code = query(answer.json()["redirect_url"])["code"]
        other = (await register(client)).json()["client_id"]
        response = await exchange(client, other, code)
        assert response.json()["error"] == "invalid_grant"

    async def test_rest_of_the_api_rejects_the_token(self, client, profile):
        _, tokens = await connect(client, [profile.id])
        for token in (tokens["access_token"], tokens["refresh_token"]):
            response = await client.get(
                "/users/me", headers={"Authorization": f"Bearer {token}"}
            )
            assert response.status_code == 401
        response = await client.post(
            "/auth/refresh", json={"refresh_token": tokens["access_token"]}
        )
        assert response.status_code == 401

    async def test_login_token_is_not_a_connector_token(
        self, client, db_session, login_as
    ):
        user = UserFactory()
        await db_session.commit()
        assert await provider.load_access_token(await login_as(user)) is None


class TestRefresh:
    async def test_refresh_replaces_the_token(self, client, profile):
        client_id, first = await connect(client, [profile.id])
        second = (await refresh(client, client_id, first["refresh_token"])).json()
        assert second["refresh_token"] != first["refresh_token"]
        assert await provider.load_access_token(second["access_token"])

    async def test_replaced_token_still_works_for_a_moment(self, client, profile):
        """A client that lost the response can ask again."""
        client_id, first = await connect(client, [profile.id])
        await refresh(client, client_id, first["refresh_token"])
        again = await refresh(client, client_id, first["refresh_token"])
        assert again.status_code == 200
        latest = await refresh(client, client_id, again.json()["refresh_token"])
        assert latest.status_code == 200

    async def test_reusing_an_old_token_ends_the_connection(
        self, client, db_session, profile
    ):
        client_id, first = await connect(client, [profile.id])
        second = (await refresh(client, client_id, first["refresh_token"])).json()
        await db_session.execute(
            update(AppConnection).values(
                refreshed_date=utc_now() - timedelta(minutes=2)
            )
        )
        await db_session.commit()

        reused = await refresh(client, client_id, first["refresh_token"])
        assert reused.json()["error"] == "invalid_grant"
        assert await provider.load_access_token(second["access_token"]) is None
        after = await refresh(client, client_id, second["refresh_token"])
        assert after.json()["error"] == "invalid_grant"

    async def test_unused_connection_expires(self, client, db_session, profile):
        client_id, tokens = await connect(client, [profile.id])
        await db_session.execute(
            update(AppConnection).values(expires_date=utc_now() - timedelta(seconds=1))
        )
        await db_session.commit()
        response = await refresh(client, client_id, tokens["refresh_token"])
        assert response.json()["error"] == "invalid_grant"


class TestDisconnect:
    async def test_disconnecting_stops_the_token_immediately(self, client, profile):
        client_id, tokens = await connect(client, [profile.id])
        listed = (await client.get("/connected-apps/")).json()["connected_apps"]
        assert [a["app_name"] for a in listed] == ["Claude"]
        assert listed[0]["profile_ids"] == [profile.id]

        response = await client.delete(f"/connected-apps/{listed[0]['id']}")
        assert response.status_code == 204
        assert await provider.load_access_token(tokens["access_token"]) is None
        refreshed = await refresh(client, client_id, tokens["refresh_token"])
        assert refreshed.json()["error"] == "invalid_grant"
        assert (await client.get("/connected-apps/")).json() == {"connected_apps": []}

    async def test_cannot_see_or_end_someone_elses(
        self, client, db_session, profile, login_as
    ):
        await connect(client, [profile.id])
        connection_id = await db_session.scalar(select(AppConnection.id))
        other = UserFactory()
        await db_session.commit()
        await login_as(other)
        assert (await client.get("/connected-apps/")).json() == {"connected_apps": []}
        response = await client.delete(f"/connected-apps/{connection_id}")
        assert response.status_code == 404

    async def test_app_can_revoke_its_own_token(self, client, profile):
        client_id, tokens = await connect(client, [profile.id])
        response = await client.post(
            "/revoke", data={"token": tokens["access_token"], "client_id": client_id}
        )
        assert response.status_code == 200
        assert await provider.load_access_token(tokens["access_token"]) is None

    async def test_signing_out_keeps_apps_connected(self, client, profile):
        _, tokens = await connect(client, [profile.id])
        await client.post("/auth/logout")
        assert await provider.load_access_token(tokens["access_token"])

    async def test_changing_the_password_disconnects_apps(self, client, profile):
        _, tokens = await connect(client, [profile.id])
        response = await client.patch(
            f"/users/{profile.user_id}", json={"plaintext_password": "NewPassword1"}
        )
        assert response.status_code == 200
        assert await provider.load_access_token(tokens["access_token"]) is None
