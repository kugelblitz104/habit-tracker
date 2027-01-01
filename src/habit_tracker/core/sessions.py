"""Signed-in sessions. Each sign-in is a row, and its tokens carry the row's id
as their `sid` claim, so deleting the row revokes them."""

from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from habit_tracker.core.clock import utc_now
from habit_tracker.core.config import settings
from habit_tracker.core.security import token_is_current
from habit_tracker.schemas.db_models import AppConnection, AppRequest, User, UserSession


def _expiry() -> datetime:
    """When a refresh token issued now expires."""
    return utc_now() + timedelta(days=settings.refresh_token_expiry_days)


async def start_session(db: AsyncSession, user: User) -> str:
    """Add a session and return its id. Also deletes sessions that expired
    without a sign-out."""
    await db.execute(delete(UserSession).where(UserSession.expires_date < utc_now()))
    session = UserSession(id=uuid4().hex, user_id=user.id, expires_date=_expiry())
    db.add(session)
    return session.id


async def extend_session(db: AsyncSession, sid: str) -> bool:
    """Keep the session as long as its newest refresh token. False if it ended."""
    extended = await db.scalar(
        update(UserSession)
        .where(UserSession.id == sid)
        .values(expires_date=_expiry())
        .returning(UserSession.id)
    )
    return extended is not None


async def end_session(db: AsyncSession, sid: str) -> None:
    await db.execute(delete(UserSession).where(UserSession.id == sid))


async def end_all_sessions(db: AsyncSession, user: User) -> None:
    """Sign the user out everywhere and disconnect every app. The version bump covers tokens issued
    before sessions were stored, which have no `sid`."""
    user.token_version += 1
    for model in (UserSession, AppConnection, AppRequest):
        await db.execute(delete(model).where(model.user_id == user.id))


async def token_is_active(db: AsyncSession, payload: dict, user: User) -> bool:
    """False once the token's session, or every session of the user, has ended."""
    if not token_is_current(payload, user.token_version):
        return False
    sid = payload.get("sid")
    return sid is None or await db.get(UserSession, sid) is not None
