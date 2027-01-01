import logging
from datetime import UTC, datetime, timedelta

import jwt
from passlib.context import CryptContext

from habit_tracker.core.config import settings

logger = logging.getLogger(__name__)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


BCRYPT_MAX_BYTES = 72


def _password_bytes(password: str) -> bytes:
    """bcrypt 5 raises on anything longer. New passwords over the limit are
    refused, but older versions cut them, so doing the same keeps those working."""
    return password.encode()[:BCRYPT_MAX_BYTES]


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(_password_bytes(plain_password), hashed_password)


def get_password_hash(plain_password: str) -> str:
    return pwd_context.hash(_password_bytes(plain_password))


def create_access_token(
    data: dict,
    expires_delta: timedelta = timedelta(minutes=settings.access_token_expiry_minutes),
    token_type: str = "access",
):
    data_to_encode = data.copy()

    data_to_encode.update(
        {"exp": datetime.now(UTC) + expires_delta, "type": token_type}
    )

    logger.debug("Creating access token")

    token = jwt.encode(
        data_to_encode, settings.secret_key, algorithm=settings.algorithm
    )
    return token


def create_refresh_token(data: dict):
    data_to_encode = data.copy()

    expire = datetime.now(UTC) + timedelta(days=settings.refresh_token_expiry_days)

    data_to_encode.update({"exp": expire, "type": "refresh"})

    return jwt.encode(data_to_encode, settings.secret_key, algorithm=settings.algorithm)


def token_is_current(payload: dict, token_version: int) -> bool:
    """True while the token's ``ver`` claim matches the user's version.

    A token without the claim counts as version 0.
    """
    return payload.get("ver", 0) == token_version


def create_reset_token(data: dict):
    data_to_encode = data.copy()

    expire = datetime.now(UTC) + timedelta(minutes=settings.reset_token_expiry_minutes)

    data_to_encode.update({"exp": expire, "type": "reset"})

    return jwt.encode(data_to_encode, settings.secret_key, algorithm=settings.algorithm)


def decode_token(token: str):
    try:
        logger.debug("Decoding token")

        payload = jwt.decode(
            token, settings.secret_key, algorithms=[settings.algorithm]
        )
        return payload
    except jwt.ExpiredSignatureError:
        logger.warning("Token has expired")
        return None
    except jwt.InvalidTokenError as e:
        logger.warning(f"Invalid token: {e!s}")
        return None
    except Exception as e:  # noqa: BLE001 - final safety net after the two
        # specific jwt exception types; decode_token must never raise for
        # any caller, so anything unexpected also degrades to "no user".
        logger.error(f"Token decoding failed: {e!s}")
        return None
