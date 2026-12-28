"""Token revocation: logout, password change and the `sid` and `ver` claims."""

from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select, update

from habit_tracker.core.clock import utc_now
from habit_tracker.core.config import settings
from habit_tracker.core.security import create_reset_token
from habit_tracker.schemas.db_models import UserSession
from tests.factories import UserFactory


async def _login(client, user):
    response = await client.post(
        "/auth/login", data={"username": user.username, "password": "password123"}
    )
    assert response.status_code == 200
    return response.json()


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _legacy_token(user, token_type):
    """A token as issued before the `ver` claim existed."""
    return jwt.encode(
        {
            "sub": str(user.id),
            "type": token_type,
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        settings.secret_key,
        algorithm=settings.algorithm,
    )


async def _refresh(client, token):
    return await client.post("/auth/refresh", json={"refresh_token": token})


async def _session_ids(db_session, user):
    return set(
        await db_session.scalars(
            select(UserSession.id).where(UserSession.user_id == user.id)
        )
    )


class TestLogout:
    async def test_logout_revokes_refresh_token(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)

        out = await client.post("/auth/logout", headers=_bearer(tokens["access_token"]))
        assert out.status_code == 200
        assert "message" in out.json()

        assert (await _refresh(client, tokens["refresh_token"])).status_code == 401

    async def test_logout_revokes_access_token(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)
        headers = _bearer(tokens["access_token"])

        assert (await client.post("/auth/logout", headers=headers)).status_code == 200
        assert (await client.get("/profiles/", headers=headers)).status_code == 401

    async def test_logout_requires_token(self, client):
        assert (await client.post("/auth/logout")).status_code == 401

    async def test_login_after_logout_issues_working_pair(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        old = await _login(client, user)
        await client.post("/auth/logout", headers=_bearer(old["access_token"]))

        new = await _login(client, user)
        assert (
            await client.get("/profiles/", headers=_bearer(new["access_token"]))
        ).status_code == 200
        assert (await _refresh(client, new["refresh_token"])).status_code == 200

    async def test_refresh_still_rotates(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)

        rotated = await _refresh(client, tokens["refresh_token"])
        assert rotated.status_code == 200
        assert (
            await client.get(
                "/profiles/", headers=_bearer(rotated.json()["access_token"])
            )
        ).status_code == 200

    async def test_logout_leaves_other_devices_signed_in(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        phone = await _login(client, user)
        laptop = await _login(client, user)

        await client.post("/auth/logout", headers=_bearer(laptop["access_token"]))

        assert (
            await client.get("/profiles/", headers=_bearer(phone["access_token"]))
        ).status_code == 200
        assert (await _refresh(client, phone["refresh_token"])).status_code == 200
        assert (await _refresh(client, laptop["refresh_token"])).status_code == 401

    async def test_logout_revokes_tokens_from_before_a_refresh(
        self, client, db_session
    ):
        user = UserFactory()
        await db_session.commit()
        first = await _login(client, user)
        rotated = (await _refresh(client, first["refresh_token"])).json()

        await client.post("/auth/logout", headers=_bearer(rotated["access_token"]))

        assert (await _refresh(client, first["refresh_token"])).status_code == 401
        assert (await _refresh(client, rotated["refresh_token"])).status_code == 401

    async def test_logout_with_a_token_without_sid_revokes_everything(
        self, client, db_session
    ):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)

        await client.post(
            "/auth/logout", headers=_bearer(_legacy_token(user, "access"))
        )

        assert (await _refresh(client, tokens["refresh_token"])).status_code == 401

    async def test_logout_deletes_only_its_session(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        await _login(client, user)
        tokens = await _login(client, user)
        assert len(await _session_ids(db_session, user)) == 2

        await client.post("/auth/logout", headers=_bearer(tokens["access_token"]))

        assert len(await _session_ids(db_session, user)) == 1


class TestSessions:
    async def test_refresh_extends_the_session(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)
        soon = utc_now() + timedelta(hours=1)
        await db_session.execute(
            update(UserSession)
            .where(UserSession.user_id == user.id)
            .values(expires_date=soon)
        )
        await db_session.commit()

        assert (await _refresh(client, tokens["refresh_token"])).status_code == 200

        expiries = await db_session.scalars(
            select(UserSession.expires_date).where(UserSession.user_id == user.id)
        )
        assert expiries.one() > soon

    async def test_refresh_without_sid_starts_a_session(self, client, db_session):
        user = UserFactory()
        await db_session.commit()

        rotated = await _refresh(client, _legacy_token(user, "refresh"))

        assert rotated.status_code == 200
        assert len(await _session_ids(db_session, user)) == 1

    async def test_sign_in_deletes_expired_sessions(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        for sid, expires in (
            ("expired", utc_now() - timedelta(hours=1)),
            ("active", utc_now() + timedelta(hours=1)),
        ):
            db_session.add(UserSession(id=sid, user_id=user.id, expires_date=expires))
        await db_session.commit()

        await _login(client, user)

        sids = await _session_ids(db_session, user)
        assert "active" in sids
        assert "expired" not in sids

    async def test_password_change_deletes_every_session(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        await _login(client, user)
        tokens = await _login(client, user)

        await client.patch(
            f"/users/{user.id}",
            json={"plaintext_password": "brandnewpassword1"},
            headers=_bearer(tokens["access_token"]),
        )

        assert await _session_ids(db_session, user) == set()


class TestVersionClaim:
    async def test_token_without_ver_accepted_for_version_zero(
        self, client, db_session
    ):
        user = UserFactory()
        await db_session.commit()

        assert (
            await client.get(
                "/profiles/", headers=_bearer(_legacy_token(user, "access"))
            )
        ).status_code == 200
        assert (
            await _refresh(client, _legacy_token(user, "refresh"))
        ).status_code == 200

    async def test_token_without_ver_rejected_after_bump(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        user.token_version += 1
        await db_session.commit()

        assert (
            await client.get(
                "/profiles/", headers=_bearer(_legacy_token(user, "access"))
            )
        ).status_code == 401
        assert (
            await _refresh(client, _legacy_token(user, "refresh"))
        ).status_code == 401


class TestPasswordChangeRevokes:
    async def test_reset_password_revokes_refresh_token(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)

        reset = await client.post(
            "/auth/reset-password",
            json={
                "token": create_reset_token(data={"sub": str(user.id)}),
                "new_password": "brandnewpassword1",
            },
        )
        assert reset.status_code == 200
        assert (await _refresh(client, tokens["refresh_token"])).status_code == 401

    async def test_user_put_password_revokes_tokens(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)
        headers = _bearer(tokens["access_token"])

        response = await client.patch(
            f"/users/{user.id}",
            json={"plaintext_password": "brandnewpassword1"},
            headers=headers,
        )
        assert response.status_code == 200
        assert (await _refresh(client, tokens["refresh_token"])).status_code == 401
        assert (await client.get("/profiles/", headers=headers)).status_code == 401

    async def test_user_patch_without_password_keeps_tokens(self, client, db_session):
        user = UserFactory()
        await db_session.commit()
        tokens = await _login(client, user)

        response = await client.patch(
            f"/users/{user.id}",
            json={"first_name": "Renamed"},
            headers=_bearer(tokens["access_token"]),
        )
        assert response.status_code == 200
        assert (await _refresh(client, tokens["refresh_token"])).status_code == 200
