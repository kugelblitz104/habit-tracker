"""OAuth sign-in for connected apps, in the form MCP clients such as Claude expect.

The MCP SDK serves the protocol: `/register`, `/authorize`, `/token`, `/revoke`
and the metadata under `/.well-known/`. `ConnectedAppProvider` is the storage
behind it. `/authorize` stores the request and sends the browser to the web
app's approval page, which answers through `routers/connected_apps.py`.

Connector tokens have their own `type`, so the rest of the API rejects them.
Codes and refresh tokens are stored hashed.
"""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import uuid4

from cryptography.fernet import InvalidToken
from fastapi import Request
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl
from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from habit_tracker.core import rate_limit
from habit_tracker.core.clock import utc_now
from habit_tracker.core.config import settings
from habit_tracker.core.crypto import decrypt_secret, encrypt_secret
from habit_tracker.core.security import create_access_token, decode_token
from habit_tracker.database import SessionLocal
from habit_tracker.schemas.db_models import AppConnection, AppRequest, OAuthClient

logger = logging.getLogger(__name__)

# What a connected app may use. Every connection gets all of them; the user
# narrows it by profile instead.
SCOPES = ["tasks", "calendar"]

TOKEN_TYPE = "connector"
ACCESS_TOKEN_TTL = timedelta(hours=1)
# A connection nobody uses ends after this long. Each refresh restarts it.
CONNECTION_TTL = timedelta(days=90)
# How long the approval page may stay open, and how long its code then lasts.
REQUEST_TTL = timedelta(minutes=30)
CODE_TTL = timedelta(minutes=5)
# Registrations outlive their connection, because an app may reconnect with the
# id it already has.
CLIENT_TTL = timedelta(days=90)
# The replaced refresh token still works for this long, for a client that never
# received its replacement or refreshes twice at once.
REFRESH_GRACE = timedelta(minutes=1)

# The hosted Claude apps all sign in through this one address.
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1"}

MCP_URL = f"{settings.public_api_url}/mcp"


def _hash(secret: str) -> str:
    """SHA-256 is enough here: these secrets are random, not chosen by people."""
    return hashlib.sha256(secret.encode()).hexdigest()


def _epoch(moment: datetime) -> int:
    """Seconds since the epoch for one of the database's naive UTC datetimes."""
    return int(moment.replace(tzinfo=UTC).timestamp())


def _is_allowed_redirect(uri: AnyUrl) -> bool:
    """Claude's own callback, or an app on the user's computer (Claude Code)."""
    return str(uri) == CLAUDE_CALLBACK or (
        uri.scheme == "http" and uri.host in LOOPBACK_HOSTS
    )


def redirect_for_approval(request: AppRequest, code: str) -> str:
    """Where the browser goes once the user approves."""
    return construct_redirect_uri(request.redirect_uri, code=code, state=request.state)


def redirect_for_denial(request: AppRequest) -> str:
    """Where the browser goes when the user declines."""
    return construct_redirect_uri(
        request.redirect_uri, error="access_denied", state=request.state
    )


def approve(request: AppRequest, user_id: int, profile_ids: list[int]) -> str:
    """Record the user's approval and return the one-time code for the app."""
    code = secrets.token_urlsafe(32)
    request.user_id = user_id
    request.profile_ids = profile_ids
    request.code_hash = _hash(code)
    request.expires_date = utc_now() + CODE_TTL
    return code


class ConnectorToken(AccessToken):
    """A verified connector token, with what the tools need to limit access."""

    user_id: int
    profile_ids: list[int]


class ConnectorRefreshToken(RefreshToken):
    connection_id: str


def _issue_tokens(connection: AppConnection) -> OAuthToken:
    """Give the connection a new refresh token and return both tokens."""
    secret = secrets.token_urlsafe(32)
    now = utc_now()
    connection.previous_refresh_hash = connection.refresh_hash
    connection.refresh_hash = _hash(secret)
    connection.refreshed_date = now
    connection.expires_date = now + CONNECTION_TTL
    return OAuthToken(
        access_token=create_access_token(
            {"sub": str(connection.user_id), "cid": connection.id},
            ACCESS_TOKEN_TTL,
            token_type=TOKEN_TYPE,
        ),
        refresh_token=f"{connection.id}.{secret}",
        expires_in=int(ACCESS_TOKEN_TTL.total_seconds()),
        scope=" ".join(SCOPES),
    )


async def _delete_stale(db: AsyncSession) -> None:
    """Drop expired requests and connections, then clients nothing refers to."""
    now = utc_now()
    await db.execute(delete(AppRequest).where(AppRequest.expires_date < now))
    await db.execute(delete(AppConnection).where(AppConnection.expires_date < now))
    await db.execute(
        delete(OAuthClient).where(
            OAuthClient.last_used_date < now - CLIENT_TTL,
            ~exists().where(AppConnection.client_id == OAuthClient.id),
            ~exists().where(AppRequest.client_id == OAuthClient.id),
        )
    )


class ConnectedAppProvider(
    OAuthAuthorizationServerProvider[
        AuthorizationCode, ConnectorRefreshToken, ConnectorToken
    ]
):
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with SessionLocal() as db:
            client = await db.get(OAuthClient, client_id)
        if client is None:
            return None
        try:
            registration = decrypt_secret(client.registration)
        except InvalidToken:
            # The encryption key changed, so the app has to register again.
            return None
        return OAuthClientInformationFull.model_validate_json(registration)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = client_info.redirect_uris or []
        if not uris or not all(_is_allowed_redirect(uri) for uri in uris):
            raise RegistrationError(
                "invalid_redirect_uri", "This server only connects to Claude"
            )
        async with SessionLocal() as db:
            await _delete_stale(db)
            db.add(
                OAuthClient(
                    id=client_info.client_id,
                    name=(client_info.client_name or "Unnamed app")[:100],
                    registration=encrypt_secret(client_info.model_dump_json()),
                )
            )
            await db.commit()

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource and params.resource.rstrip("/") != MCP_URL:
            raise AuthorizeError("invalid_target", "Unknown resource")
        request = AppRequest(
            id=secrets.token_urlsafe(32),
            client_id=client.client_id,
            redirect_uri=str(params.redirect_uri),
            redirect_uri_explicit=params.redirect_uri_provided_explicitly,
            state=params.state,
            code_challenge=params.code_challenge,
            expires_date=utc_now() + REQUEST_TTL,
        )
        async with SessionLocal() as db:
            await _delete_stale(db)
            await db.execute(
                update(OAuthClient)
                .where(OAuthClient.id == client.client_id)
                .values(last_used_date=utc_now())
            )
            db.add(request)
            await db.commit()
        return f"{settings.web_url}/connect?{urlencode({'request': request.id})}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        async with SessionLocal() as db:
            request = await db.scalar(
                select(AppRequest).where(
                    AppRequest.code_hash == _hash(authorization_code),
                    AppRequest.client_id == client.client_id,
                )
            )
        if request is None:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=SCOPES,
            expires_at=_epoch(request.expires_date),
            client_id=request.client_id,
            code_challenge=request.code_challenge,
            redirect_uri=AnyUrl(request.redirect_uri),
            redirect_uri_provided_explicitly=request.redirect_uri_explicit,
            resource=MCP_URL,
            subject=str(request.user_id),
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        async with SessionLocal() as db:
            # Deleting the row is what makes a code work once.
            request = await db.scalar(
                delete(AppRequest)
                .where(AppRequest.code_hash == _hash(authorization_code.code))
                .returning(AppRequest)
            )
            if request is None or request.user_id is None:
                raise TokenError("invalid_grant", "authorization code was already used")
            connection = AppConnection(
                id=uuid4().hex,
                user_id=request.user_id,
                client_id=request.client_id,
                profile_ids=request.profile_ids,
            )
            tokens = _issue_tokens(connection)
            db.add(connection)
            await db.commit()
        return tokens

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> ConnectorRefreshToken | None:
        connection_id, _, _ = refresh_token.partition(".")
        async with SessionLocal() as db:
            connection = await db.get(AppConnection, connection_id)
        if connection is None or connection.client_id != client.client_id:
            return None
        return ConnectorRefreshToken(
            token=refresh_token,
            client_id=connection.client_id,
            scopes=SCOPES,
            expires_at=_epoch(connection.expires_date),
            resource=MCP_URL,
            subject=str(connection.user_id),
            connection_id=connection.id,
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: ConnectorRefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        presented = _hash(refresh_token.token.partition(".")[2])
        async with SessionLocal() as db:
            # Locked, so two refreshes at once take turns.
            connection = await db.get(
                AppConnection, refresh_token.connection_id, with_for_update=True
            )
            if connection is None:
                raise TokenError("invalid_grant", "connection has ended")
            in_grace = (
                presented == connection.previous_refresh_hash
                and utc_now() - connection.refreshed_date < REFRESH_GRACE
            )
            if presented != connection.refresh_hash and not in_grace:
                # An old token is in use, so two parties hold this connection's
                # tokens. End it for both; the user can connect again.
                logger.warning("Ended connection of user %s", connection.user_id)
                await db.delete(connection)
                await db.commit()
                raise TokenError("invalid_grant", "refresh token was already used")
            tokens = _issue_tokens(connection)
            await db.commit()
        return tokens

    async def load_access_token(self, token: str) -> ConnectorToken | None:
        payload = decode_token(token)
        if payload is None or payload.get("type") != TOKEN_TYPE:
            return None
        async with SessionLocal() as db:
            # Read on every call, so disconnecting takes effect immediately.
            connection = await db.get(AppConnection, payload["cid"])
        if connection is None:
            return None
        return ConnectorToken(
            token=token,
            client_id=connection.client_id,
            scopes=SCOPES,
            expires_at=payload["exp"],
            resource=MCP_URL,
            subject=str(connection.user_id),
            user_id=connection.user_id,
            profile_ids=connection.profile_ids,
        )

    async def verify_token(self, token: str) -> ConnectorToken | None:
        """What the MCP server calls for each request to `/mcp`."""
        return await self.load_access_token(token)

    async def revoke_token(self, token: ConnectorToken | ConnectorRefreshToken) -> None:
        if isinstance(token, ConnectorRefreshToken):
            connection_id = token.connection_id
        else:
            connection_id = (decode_token(token.token) or {}).get("cid")
        async with SessionLocal() as db:
            await db.execute(
                delete(AppConnection).where(AppConnection.id == connection_id)
            )
            await db.commit()


provider = ConnectedAppProvider()


def _rate_limited(app: ASGIApp, name: str) -> ASGIApp:
    """Apply LIMITS[name] per client IP to one of the SDK's routes."""
    check = rate_limit.limit_by_ip(name)

    async def limited(scope: Scope, receive: Receive, send: Send) -> None:
        await check(Request(scope))
        await app(scope, receive, send)

    return limited


def oauth_routes() -> list[Route]:
    """The SDK's OAuth routes, rate limited. Not part of /openapi.json."""
    routes = create_auth_routes(
        provider,
        issuer_url=AnyHttpUrl(settings.public_api_url),
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES
        ),
        revocation_options=RevocationOptions(enabled=True),
    )
    limits = {"/register": "oauth_register", "/authorize": "oauth_authorize"}
    for route in routes:
        name = limits.get(route.path, "oauth")
        route.app = _rate_limited(route.app, name)
    return routes
