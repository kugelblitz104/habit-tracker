import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.cors import CORSMiddleware

from habit_tracker.connector import oauth
from habit_tracker.connector.server import Connector
from habit_tracker.core.config import settings
from habit_tracker.core.dependencies import get_db
from habit_tracker.database import SessionLocal
from habit_tracker.routers import (
    auth,
    backup,
    calendar_connections,
    connected_apps,
    countdown_categories,
    countdowns,
    habit_detail,
    habit_profile_reads,
    habit_reads,
    habits,
    imports,
    integrations,
    journal,
    profiles,
    projects,
    push,
    tasks,
    time_entries,
    trackers,
    users,
)
from habit_tracker.services import notifications, web_push

# Empty strings are filtered out so a blank CORS_ORIGINS doesn't become [""],
# which matches no origin and silently blocks every browser request.
CORS_ORIGINS = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

connector = Connector()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Run the connector, and the reminder loop when VAPID is configured, for the
    life of the process.

    httpx's ASGITransport does not run lifespan, so tests never start it.
    """
    scheduler = None
    if settings.vapid_private_key and not settings.vapid_subject:
        logger.warning(
            "VAPID_PRIVATE_KEY is set without VAPID_SUBJECT; reminders are off"
        )
    if web_push.is_configured():
        scheduler = asyncio.create_task(notifications.run(SessionLocal, web_push.send))
    async with connector.run():
        yield
    if scheduler:
        scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    # Allow any localhost / 127.0.0.1 port in development so the Vite dev server
    # works regardless of which port it lands on (5173, 5174, ...). Production
    # origins are still pinned via CORS_ORIGINS above.
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(users.router)
app.include_router(profiles.router)
app.include_router(projects.router)
app.include_router(tasks.router)
app.include_router(time_entries.router)
# Route precedence and OpenAPI path order both follow include order: the static
# /habits paths must be registered before /habits/{habit_id}.
app.include_router(habits.router)
app.include_router(habit_profile_reads.router)
app.include_router(habit_detail.router)
app.include_router(habit_reads.router)
app.include_router(trackers.router)
app.include_router(auth.router)
app.include_router(imports.router)
app.include_router(calendar_connections.router)
app.include_router(integrations.router)
app.include_router(countdown_categories.router)
app.include_router(countdowns.router)
app.include_router(backup.router)
app.include_router(journal.router)
app.include_router(push.router)
app.include_router(connected_apps.router)
app.router.routes.extend([*oauth.oauth_routes(), *connector.routes()])


# Kept out of /openapi.json: the front-end generates its client from the schema,
# and a readiness probe is for the orchestrator, not the client.
@app.get("/health", include_in_schema=False)
async def health(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, str]:
    try:
        await db.execute(text("SELECT 1"))
    except SQLAlchemyError as e:
        logger.warning(f"Health check failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from e
    return {"status": "ok"}
