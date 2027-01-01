"""The web app's side of connecting an app: the approval page and the list in
Settings. The app's own side is `connector/oauth.py`."""

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from habit_tracker.connector import oauth
from habit_tracker.core.clock import utc_now
from habit_tracker.core.dependencies import get_current_user, get_db
from habit_tracker.models import (
    AppRequestAnswer,
    AppRequestApproval,
    AppRequestRead,
    ConnectedAppList,
    ConnectedAppRead,
)
from habit_tracker.schemas.db_models import AppConnection, AppRequest, Profile, User

router = APIRouter(
    prefix="/connected-apps",
    tags=["connected-apps"],
    responses={404: {"description": "Not found"}},
)


async def _get_open_request(db: AsyncSession, request_id: str) -> AppRequest:
    """Fetch a request that is still waiting for an answer, or raise 404."""
    request = await db.get(AppRequest, request_id)
    if (
        request is None
        or request.code_hash is not None
        or request.expires_date < utc_now()
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This request has expired. Start again from the app.",
        )
    return request


@router.get("/", summary="List connected apps")
async def list_connected_apps(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ConnectedAppList:
    """List the apps the current user has connected, newest first."""
    connections = await db.scalars(
        select(AppConnection)
        .where(
            AppConnection.user_id == current_user.id,
            AppConnection.expires_date >= utc_now(),
        )
        .order_by(AppConnection.created_date.desc(), AppConnection.id)
    )
    return ConnectedAppList(
        connected_apps=[
            ConnectedAppRead(
                id=c.id,
                app_name=c.client.name,
                profile_ids=c.profile_ids,
                created_date=c.created_date,
            )
            for c in connections
        ]
    )


@router.delete(
    "/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disconnect an app",
)
async def disconnect_app(
    connection_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """Disconnect an app. Its tokens stop working immediately."""
    connection = await db.get(AppConnection, connection_id)
    if connection is None or connection.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Connected app not found"
        )
    await db.delete(connection)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/requests/{request_id}", summary="Get an app's request to connect")
async def read_app_request(
    request_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_user)],
) -> AppRequestRead:
    """Describe an app that is waiting for approval, for the approval page."""
    request = await _get_open_request(db, request_id)
    return AppRequestRead(
        app_name=request.client.name,
        redirect_host=urlsplit(request.redirect_uri).hostname or "",
        expires_date=request.expires_date,
    )


@router.post("/requests/{request_id}/approve", summary="Approve an app")
async def approve_app_request(
    request_id: str,
    approval: AppRequestApproval,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AppRequestAnswer:
    """
    Let the app use the tasks and calendar of the given profiles. The browser
    must then go to **redirect_url**, which finishes connecting.

    - **profile_ids**: The current user's profiles that the app may use
    """
    request = await _get_open_request(db, request_id)
    profile_ids = sorted(set(approval.profile_ids))
    # Deliberately not get_owned_profile: an admin may not share someone
    # else's profile with an app.
    owned = await db.scalar(
        select(func.count(Profile.id)).where(
            Profile.id.in_(profile_ids), Profile.user_id == current_user.id
        )
    )
    if owned != len(profile_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found"
        )
    code = oauth.approve(request, current_user.id, profile_ids)
    redirect_url = oauth.redirect_for_approval(request, code)
    await db.commit()
    return AppRequestAnswer(redirect_url=redirect_url)


@router.post("/requests/{request_id}/deny", summary="Decline an app")
async def deny_app_request(
    request_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_user)],
) -> AppRequestAnswer:
    """Decline the app. The browser must then go to **redirect_url**, which tells
    the app."""
    request = await _get_open_request(db, request_id)
    redirect_url = oauth.redirect_for_denial(request)
    await db.delete(request)
    await db.commit()
    return AppRequestAnswer(redirect_url=redirect_url)
