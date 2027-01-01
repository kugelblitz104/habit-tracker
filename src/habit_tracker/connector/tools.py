"""The tools a connected app gets: tasks, and calendars read-only.

Each tool sees only the profiles the user approved. Ownership is checked here
rather than with `core.dependencies`, whose helpers let an admin reach every
user's data.

Statuses and priorities are words, because the API's numbers mean nothing to a
model.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from habit_tracker.connector.oauth import ConnectorToken
from habit_tracker.constants import CLOSED_STATUSES, TaskPriority, TaskStatus
from habit_tracker.core.dependencies import resolve_timezone
from habit_tracker.database import SessionLocal
from habit_tracker.models import CalendarEventRead, TaskCreate, TaskUpdate
from habit_tracker.schemas.db_models import Profile, Project, Task
from habit_tracker.services.calendar_events import get_ics_fetcher, load_events
from habit_tracker.services.tasks import add_task, apply_task_update

Status = Literal[
    "open",
    "in_progress",
    "scheduled",
    "blocked",
    "needs_info",
    "deferred",
    "pending",
    "done",
    "cancelled",
]
Priority = Literal["none", "low", "medium", "high"]
Clearable = Literal[
    "notes",
    "due_date",
    "due_time",
    "scheduled_date",
    "scheduled_time",
    "block_reason",
    "project_id",
    "parent_id",
]

ProfileId = Annotated[
    int | None,
    Field(description="Profile id. Leave out to cover every profile you can use."),
]
StatusField = Annotated[
    Status | None,
    Field(
        description=(
            "pending: my part is done and someone else has to confirm. "
            "needs_info: waiting for an answer. "
            "done and cancelled close the task."
        )
    ),
]
PriorityField = Annotated[Priority | None, Field()]
Notes = Annotated[str | None, Field(description="Markdown")]
DueTime = Annotated[
    time | None, Field(description="Local time in the profile's time zone")
]
ScheduledDate = Annotated[
    date | None,
    Field(
        description=(
            "The day to work on it. Only a task with status scheduled has one, so "
            "setting it also sets that status."
        )
    ),
]
ParentId = Annotated[
    int | None,
    Field(description="Makes this a subtask of that task. One level deep only."),
]


class ProjectInfo(BaseModel):
    id: int
    name: str


class ProfileInfo(BaseModel):
    id: int
    name: str
    timezone: str | None
    local_time: datetime | None
    calendar_enabled: bool
    projects: list[ProjectInfo]


class Profiles(BaseModel):
    profiles: list[ProfileInfo]


class TaskSummary(BaseModel):
    id: int
    profile_id: int
    title: str
    status: Status
    priority: Priority
    due_date: date | None
    due_time: time | None
    scheduled_date: date | None
    scheduled_time: time | None
    block_reason: str | None
    project_id: int | None
    parent_id: int | None


class TaskDetail(TaskSummary):
    notes: str | None
    external_ref: str | None
    external_url: str | None
    created: datetime
    closed: datetime | None
    subtasks: list[TaskSummary]


class TaskPage(BaseModel):
    tasks: list[TaskSummary]
    total: int = Field(description="Matching tasks, including those not returned")


class Event(BaseModel):
    profile_id: int
    calendar: str
    title: str
    location: str | None
    all_day: bool
    start: datetime | date
    end: datetime | date | None = Field(
        description="For an all-day event, its last day"
    )


class Events(BaseModel):
    events: list[Event]
    problems: list[str] = Field(
        description="Calendars that are missing from the result or may be out of date"
    )


def _status(value: int) -> Status:
    return TaskStatus(value).name.lower()  # pyright: ignore[reportReturnType]


def _summary_fields(task: Task) -> dict:
    return {
        "id": task.id,
        "profile_id": task.profile_id,
        "title": task.title,
        "status": _status(task.status),
        "priority": TaskPriority(task.priority).name.lower(),
        "due_date": task.due_date,
        "due_time": task.due_time,
        "scheduled_date": task.scheduled_date,
        "scheduled_time": task.scheduled_time,
        "block_reason": task.block_reason,
        "project_id": task.project_id,
        "parent_id": task.parent_id,
    }


def _summary(task: Task) -> TaskSummary:
    return TaskSummary(**_summary_fields(task))


async def _detail(db: AsyncSession, task: Task) -> TaskDetail:
    subtasks = await db.scalars(
        select(Task)
        .where(Task.parent_id == task.id)
        .order_by(Task.sort_order, Task.created_date, Task.id)
    )
    return TaskDetail(
        **_summary_fields(task),
        notes=task.notes,
        external_ref=task.external_ref,
        external_url=task.external_url,
        created=task.created_date.replace(tzinfo=UTC),
        closed=task.closed_date.replace(tzinfo=UTC) if task.closed_date else None,
        subtasks=[_summary(t) for t in subtasks],
    )


class _Access:
    """The database, limited to what the calling app was approved for."""

    def __init__(self, db: AsyncSession, profiles: Sequence[Profile]) -> None:
        self.db = db
        self.profiles = {profile.id: profile for profile in profiles}

    def choose(self, profile_id: int | None) -> list[Profile]:
        """The named profile, or all of them."""
        if profile_id is None:
            return list(self.profiles.values())
        if profile_id not in self.profiles:
            raise ToolError("Profile not found, or not shared with this app")
        return [self.profiles[profile_id]]

    async def task(self, task_id: int) -> Task:
        task = await self.db.get(Task, task_id)
        if task is None or task.profile_id not in self.profiles:
            raise ToolError("Task not found")
        return task


@asynccontextmanager
async def _access() -> AsyncIterator[_Access]:
    """Open the database for the calling app, and turn a refusal from the
    services into a message the model can read."""
    token = get_access_token()
    if not isinstance(token, ConnectorToken):
        raise ToolError("Not connected")
    async with SessionLocal() as db:
        profiles = await db.scalars(
            select(Profile)
            .where(Profile.user_id == token.user_id, Profile.id.in_(token.profile_ids))
            .order_by(Profile.created_date, Profile.id)
        )
        try:
            yield _Access(db, profiles.all())
        except HTTPException as exc:
            raise ToolError(str(exc.detail)) from exc
        except ValidationError as exc:
            raise ToolError(
                "; ".join(
                    f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
                    for error in exc.errors()
                )
            ) from exc


async def list_profiles() -> Profiles:
    """List the profiles this connection can use, with their projects, time zone
    and local time."""
    async with _access() as access:
        projects = await access.db.scalars(
            select(Project)
            .where(Project.profile_id.in_(access.profiles), Project.archived.is_(False))
            .order_by(Project.name, Project.id)
        )
        by_profile: dict[int, list[ProjectInfo]] = {}
        for project in projects:
            by_profile.setdefault(project.profile_id, []).append(
                ProjectInfo(id=project.id, name=project.name)
            )
        return Profiles(
            profiles=[
                ProfileInfo(
                    id=p.id,
                    name=p.name,
                    timezone=p.timezone,
                    local_time=(
                        datetime.now(ZoneInfo(p.timezone)).replace(microsecond=0)
                        if p.timezone
                        else None
                    ),
                    calendar_enabled=p.calendar_enabled,
                    projects=by_profile.get(p.id, []),
                )
                for p in access.profiles.values()
            ]
        )


async def list_tasks(
    profile_id: ProfileId = None,
    project_id: int | None = None,
    status: Annotated[
        list[Status] | None,
        Field(description="Only these statuses. Default: every task not closed."),
    ] = None,
    due_by: Annotated[
        date | None,
        Field(description="Only tasks due on or before this day, overdue included"),
    ] = None,
    search: Annotated[
        str | None, Field(description="Text to find in the title or notes")
    ] = None,
    limit: Annotated[int, Field(ge=1, le=100)] = 50,
    offset: Annotated[int, Field(ge=0)] = 0,
) -> TaskPage:
    """List tasks, highest priority first, then by due date. Subtasks are listed
    as tasks with a parent_id. Use get_task for a task's notes."""
    async with _access() as access:
        query = select(Task).where(
            Task.profile_id.in_([p.id for p in access.choose(profile_id)])
        )
        if project_id is not None:
            query = query.where(Task.project_id == project_id)
        if status:
            query = query.where(
                Task.status.in_([TaskStatus[s.upper()].value for s in status])
            )
        else:
            query = query.where(Task.status.not_in(CLOSED_STATUSES))
        if due_by is not None:
            query = query.where(Task.due_date <= due_by)
        if search:
            query = query.where(
                or_(
                    Task.title.icontains(search, autoescape=True),
                    Task.notes.icontains(search, autoescape=True),
                )
            )
        total = await access.db.scalar(
            select(func.count()).select_from(query.subquery())
        )
        tasks = await access.db.scalars(
            query.order_by(
                Task.priority.desc(),
                Task.due_date.asc().nulls_last(),
                Task.created_date,
                Task.id,
            )
            .limit(limit)
            .offset(offset)
        )
        return TaskPage(tasks=[_summary(t) for t in tasks], total=total or 0)


async def get_task(task_id: int) -> TaskDetail:
    """Get one task with its notes and subtasks."""
    async with _access() as access:
        return await _detail(access.db, await access.task(task_id))


def _task_fields(
    status: Status | None,
    priority: Priority | None,
    scheduled_date: date | None,
    fields: dict,
) -> dict:
    """The given fields as the API's models take them, without the ones left out."""
    data = {key: value for key, value in fields.items() if value is not None}
    if priority is not None:
        data["priority"] = TaskPriority[priority.upper()].value
    if scheduled_date is not None:
        if status not in (None, "scheduled"):
            raise ToolError("Only a task with status scheduled has a scheduled_date")
        data["scheduled_date"] = scheduled_date
        status = "scheduled"
    if status is not None:
        data["status"] = TaskStatus[status.upper()].value
    return data


async def create_task(
    title: str,
    profile_id: Annotated[
        int | None, Field(description="Required if you can use several profiles")
    ] = None,
    notes: Notes = None,
    priority: PriorityField = None,
    status: StatusField = None,
    due_date: date | None = None,
    due_time: DueTime = None,
    scheduled_date: ScheduledDate = None,
    scheduled_time: DueTime = None,
    block_reason: str | None = None,
    project_id: int | None = None,
    parent_id: ParentId = None,
) -> TaskDetail:
    """Create a task, or a subtask when parent_id is given."""
    async with _access() as access:
        profiles = access.choose(profile_id)
        if len(profiles) != 1:
            raise ToolError("Say which profile_id to use; list_profiles has them")
        data = _task_fields(
            status,
            priority,
            scheduled_date,
            {
                "title": title,
                "profile_id": profiles[0].id,
                "notes": notes,
                "due_date": due_date,
                "due_time": due_time,
                "scheduled_time": scheduled_time,
                "block_reason": block_reason,
                "project_id": project_id,
                "parent_id": parent_id,
            },
        )
        task = await add_task(access.db, TaskCreate(**data).model_dump())
        await access.db.commit()
        return await _detail(access.db, task)


async def update_task(
    task_id: int,
    title: str | None = None,
    notes: Annotated[
        str | None,
        Field(description="Markdown. Replaces all the notes, so read them first."),
    ] = None,
    priority: PriorityField = None,
    status: StatusField = None,
    due_date: date | None = None,
    due_time: DueTime = None,
    scheduled_date: ScheduledDate = None,
    scheduled_time: DueTime = None,
    block_reason: str | None = None,
    project_id: int | None = None,
    parent_id: ParentId = None,
    clear: Annotated[
        list[Clearable] | None, Field(description="Fields to empty")
    ] = None,
) -> TaskDetail:
    """Change a task: edit, reschedule, complete, cancel or reopen it. Only the
    fields you give change."""
    async with _access() as access:
        task = await access.task(task_id)
        data = _task_fields(
            status,
            priority,
            scheduled_date,
            {
                "title": title,
                "notes": notes,
                "due_date": due_date,
                "due_time": due_time,
                "scheduled_time": scheduled_time,
                "block_reason": block_reason,
                "project_id": project_id,
                "parent_id": parent_id,
            },
        )
        both = sorted(data.keys() & set(clear or []))
        if both:
            raise ToolError(f"Both set and cleared: {', '.join(both)}")
        data |= dict.fromkeys(clear or [])
        if not data:
            raise ToolError("Nothing to change")
        await apply_task_update(
            access.db,
            task,
            access.profiles[task.profile_id],
            TaskUpdate(**data).model_dump(exclude_unset=True),
        )
        await access.db.commit()
        return await _detail(access.db, task)


def _event(event: CalendarEventRead, profile_id: int, zone: ZoneInfo) -> Event:
    start: datetime | date
    end: datetime | date | None
    if event.all_day:
        start = event.start.date()
        # A feed gives the day after the last one.
        end = event.end.date() - timedelta(days=1) if event.end else start
        end = max(start, end)
    else:
        start, end = (
            # A time without a zone means local time, wherever the reader is.
            moment.replace(tzinfo=zone)
            if moment.tzinfo is None
            else moment.astimezone(zone)
            for moment in (event.start, event.end or event.start)
        )
        end = end if event.end else None
    return Event(
        profile_id=profile_id,
        calendar=event.calendar_name,
        title=event.title,
        location=event.location,
        all_day=event.all_day,
        start=start,
        end=end,
    )


async def list_events(
    profile_id: ProfileId = None,
    first_day: Annotated[date | None, Field(description="Default: today")] = None,
    days: Annotated[int, Field(ge=1, le=14, description="How many days")] = 1,
    timezone: Annotated[
        str | None,
        Field(
            description=(
                "IANA name such as America/New_York. Default: the profile's. "
                "Required for a profile without one."
            )
        ),
    ] = None,
) -> Events:
    """List calendar events, repeating ones included. An event that lasts several
    days is listed once. Calendars are read-only and refresh every 15 minutes."""
    async with _access() as access:
        events: list[Event] = []
        problems: list[str] = []
        for profile in access.choose(profile_id):
            if not profile.calendar_enabled:
                problems.append(f"{profile.name}: the calendar is turned off")
                continue
            zone = resolve_timezone(timezone or profile.timezone)
            if zone is None:
                raise ToolError(f"{profile.name} has no time zone; pass timezone")
            found, errors = await load_events(
                access.db,
                profile.id,
                first_day or datetime.now(zone).date(),
                days,
                zone,
                get_ics_fetcher(),
            )
            problems += [f"{profile.name}, {error}" for error in errors]
            for event in found:
                converted = _event(event, profile.id, zone)
                if converted not in events:
                    events.append(converted)
        return Events(events=events, problems=problems)


def register(server: MCPServer) -> None:
    """Add every tool to `server`, labelled so that an app knows which ones
    change something."""
    reads = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    adds = ToolAnnotations(
        read_only_hint=False, destructive_hint=False, open_world_hint=False
    )
    changes = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=False,
    )
    server.tool(title="List profiles", annotations=reads)(list_profiles)
    server.tool(title="List tasks", annotations=reads)(list_tasks)
    server.tool(title="Get a task", annotations=reads)(get_task)
    server.tool(title="List calendar events", annotations=reads)(list_events)
    server.tool(title="Create a task", annotations=adds)(create_task)
    server.tool(title="Update a task", annotations=changes)(update_task)
