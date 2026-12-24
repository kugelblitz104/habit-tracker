from datetime import timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    status,
)
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from habit_tracker.core import rate_limit
from habit_tracker.core.clock import utc_now
from habit_tracker.core.config import settings
from habit_tracker.core.dependencies import (
    get_current_user,
    get_db,
    oauth2_scheme,
    token_is_active,
)
from habit_tracker.core.email import send_password_reset_email
from habit_tracker.core.security import (
    create_access_token,
    create_refresh_token,
    create_reset_token,
    decode_token,
    get_password_hash,
    verify_password,
)
from habit_tracker.models.users import (
    ForgotPasswordRequest,
    MessageResponse,
    RefreshTokenRequest,
    ResetPasswordRequest,
    Token,
    UserCreate,
)
from habit_tracker.schemas.db_models import Profile, RevokedSession, User

router = APIRouter(prefix="/auth", tags=["authentication"])


def _issue_tokens(user: User, sid: str | None = None) -> dict:
    """A token pair for `sid`, or for a new session when none is given."""
    claims = {
        "sub": str(user.id),
        "ver": user.token_version,
        "sid": sid or uuid4().hex,
    }
    return {
        "access_token": create_access_token(data=claims),
        "refresh_token": create_refresh_token(data=claims),
        "token_type": "bearer",
    }


@router.post(
    "/register",
    response_model=Token,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit.limit_by_ip("register"))],
)
async def register(user_data: UserCreate, db: Annotated[AsyncSession, Depends(get_db)]):
    if not settings.registration_enabled:
        any_user = await db.execute(select(User.id).limit(1))
        if any_user.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Registration is disabled on this server",
            )

    # Check if user exists
    preexisting_user_ = await db.execute(
        select(User).filter(User.email == user_data.email)
    )
    preexisting_user = preexisting_user_.scalar_one_or_none()
    if preexisting_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered"
        )

    preexisting_user_ = await db.execute(
        select(User).filter(User.username == user_data.username)
    )
    preexisting_user = preexisting_user_.scalar_one_or_none()
    if preexisting_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken"
        )

    # Create new user
    hashed_password = get_password_hash(user_data.plaintext_password)
    new_user = User(
        username=user_data.username,
        first_name=user_data.first_name,
        last_name=user_data.last_name,
        email=user_data.email,
        password_hash=hashed_password,
    )

    db.add(new_user)
    await db.flush()  # assign new_user.id before creating the default profile

    # Every user needs at least one profile - create the default "Personal"
    # profile in the same transaction (mirrors the migration backfill)
    default_profile = Profile(user_id=new_user.id, name="Personal")
    db.add(default_profile)

    await db.commit()
    await db.refresh(new_user)

    return _issue_tokens(new_user)


@router.post(
    "/login",
    dependencies=[Depends(rate_limit.limit_by_ip("login"))],
    response_model=Token,
)
async def login(
    request: Request,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """
    OAuth2 compatible token login, get an access token for future requests.

    Use username (or email) and password to login.
    The username field accepts either username or email.
    """
    # The OAuth2 "username" field accepts either the username or the email —
    # both columns are unique, so a single OR lookup resolves the account.
    identifier = form_data.username
    # Only failed logins count toward this limit: recorded on a wrong password,
    # cleared on success. Keyed on the IP too, so an attacker who trips it
    # blocks only their own address, not the account owner.
    account_key = (
        f"login-account:{identifier.strip().lower()}:{rate_limit.client_ip(request)}"
    )
    wait = rate_limit.retry_after(account_key, rate_limit.LIMITS["login_failures"])
    if wait:
        raise rate_limit.too_many(wait)
    user = await db.execute(
        select(User).filter((User.username == identifier) | (User.email == identifier))
    )
    user = user.scalar_one_or_none()

    if not user or not verify_password(form_data.password, user.password_hash):
        rate_limit.record(account_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username/email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    rate_limit.clear(account_key)
    return _issue_tokens(user)


@router.post(
    "/refresh",
    dependencies=[Depends(rate_limit.limit_by_ip("refresh"))],
    response_model=Token,
)
async def refresh_token(
    request: RefreshTokenRequest, db: Annotated[AsyncSession, Depends(get_db)]
):
    payload = decode_token(request.refresh_token)

    if payload is None or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )

    user = await db.execute(select(User).filter(User.id == int(user_id)))
    user = user.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user"
        )

    if not await token_is_active(db, payload, user):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )

    return _issue_tokens(user, sid=payload.get("sid"))


@router.post("/logout", response_model=MessageResponse)
async def logout(
    current_user: Annotated[User, Depends(get_current_user)],
    token: Annotated[str, Depends(oauth2_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Revoke the access and refresh tokens of the session that called this.

    Other devices stay signed in. Changing the password signs out all of them.
    """
    sid = (decode_token(token) or {}).get("sid")
    if sid is None:
        # Issued before sessions had ids, so it can only be revoked with the rest.
        current_user.token_version += 1
    else:
        await db.execute(
            insert(RevokedSession)
            .values(sid=sid, user_id=current_user.id, revoked_date=utc_now())
            .on_conflict_do_nothing()
        )
        # Every token of a session this old has expired on its own.
        expired = utc_now() - timedelta(days=settings.refresh_token_expiry_days)
        await db.execute(
            delete(RevokedSession).where(RevokedSession.revoked_date < expired)
        )
    await db.commit()
    return {"message": "Signed out."}


@router.post(
    "/forgot-password",
    dependencies=[Depends(rate_limit.limit_by_ip("forgot_password"))],
    response_model=MessageResponse,
)
async def forgot_password(
    request: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Begin a password reset.

    Always returns the same response whether or not the email is registered, so
    the endpoint can't be used to enumerate accounts. When a matching user
    exists, a short-lived reset link is emailed (or logged, in dev) in the
    background so the response time doesn't reveal whether an account was found.
    """
    result = await db.execute(select(User).filter(User.email == request.email))
    user = result.scalar_one_or_none()

    if user:
        reset_token = create_reset_token(data={"sub": str(user.id)})
        reset_link = f"{settings.reset_url_base}?token={reset_token}"
        background_tasks.add_task(send_password_reset_email, user.email, reset_link)

    return {
        "message": (
            "If an account exists for that email, a password reset link has been sent."
        )
    }


@router.post(
    "/reset-password",
    dependencies=[Depends(rate_limit.limit_by_ip("reset_password"))],
    response_model=MessageResponse,
)
async def reset_password(
    request: ResetPasswordRequest, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Complete a password reset using the token from the emailed link.

    The token is a stateless JWT with ``type == "reset"``; a bad/expired/
    wrong-type token all yield the same generic 400 so nothing is leaked. The
    ~30-minute expiry bounds the window in which a leaked link is usable.
    """
    payload = decode_token(request.token)

    if payload is None or payload.get("type") != "reset":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset token",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset token",
        )

    result = await db.execute(select(User).filter(User.id == int(user_id)))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset token",
        )

    user.password_hash = get_password_hash(request.new_password)
    user.token_version += 1
    user.updated_date = utc_now()
    await db.commit()

    return {"message": "Your password has been reset. You can now sign in."}
