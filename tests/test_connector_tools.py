"""The tools at `/mcp`, called over HTTP the way Claude calls them."""

from contextlib import asynccontextmanager
from datetime import date, time

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from starlette.applications import Starlette

from habit_tracker.connector import tools
from habit_tracker.connector.server import Connector
from habit_tracker.constants import TaskPriority, TaskStatus
from habit_tracker.schemas.db_models import AppConnection, Task
from tests.factories import (
    AdminUserFactory,
    CalendarConnectionFactory,
    ProfileFactory,
    ProjectFactory,
    TaskFactory,
    UserFactory,
)
from tests.fixtures_ics import FakeFetcher
from tests.oauth_flow import connect

HEADERS = {"Accept": "application/json, text/event-stream"}


@asynccontextmanager
async def _mcp_client():
    connector = Connector()
    app = Starlette(routes=connector.routes())
    async with (
        connector.run(),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers=HEADERS
        ) as client,
    ):
        yield client


async def _rpc(client, method, token=None, **params):
    return await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {token}"} if token else {},
    )


class Claude:
    """An app connected to the given profiles."""

    def __init__(self, token):
        self.token = token

    async def result(self, name, **arguments):
        async with _mcp_client() as client:
            response = await _rpc(
                client, "tools/call", self.token, name=name, arguments=arguments
            )
        assert response.status_code == 200, response.text
        return response.json()["result"]

    async def call(self, name, **arguments):
        result = await self.result(name, **arguments)
        assert not result.get("isError"), result["content"]
        return result["structuredContent"]

    async def error(self, name, **arguments):
        result = await self.result(name, **arguments)
        assert result["isError"]
        return result["content"][0]["text"]


@pytest.fixture
async def connected(client, connector_db, login_as):
    """Callable: log in as the profiles' owner and connect Claude to them."""

    async def _connect(*profiles):
        await connector_db.commit()
        await login_as(profiles[0].user)
        _, tokens = await connect(client, [p.id for p in profiles])
        return Claude(tokens["access_token"])

    return _connect


@pytest.fixture
def profile(db_session):
    return ProfileFactory(user=UserFactory(), timezone="America/New_York")


class TestAccess:
    async def test_no_token_points_to_the_sign_in(self):
        async with _mcp_client() as client:
            response = await _rpc(client, "tools/list")
            metadata = await client.get("/.well-known/oauth-protected-resource/mcp")
        assert response.status_code == 401
        assert (
            'resource_metadata="http://localhost:8080/.well-known/'
            'oauth-protected-resource/mcp"' in response.headers["www-authenticate"]
        )
        assert metadata.json()["resource"] == "http://localhost:8080/mcp"
        assert metadata.json()["scopes_supported"] == ["tasks", "calendar"]

    async def test_login_token_is_refused(self, connector_db, login_as):
        user = UserFactory()
        await connector_db.commit()
        token = await login_as(user)
        async with _mcp_client() as client:
            assert (await _rpc(client, "tools/list", token)).status_code == 401

    async def test_disconnected_app_is_refused(self, connected, profile, db_session):
        claude = await connected(profile)
        await db_session.delete(await db_session.scalar(select(AppConnection)))
        await db_session.commit()
        async with _mcp_client() as client:
            response = await _rpc(client, "tools/list", claude.token)
        assert response.status_code == 401

    async def test_tools_say_whether_they_change_anything(self, connected, profile):
        claude = await connected(profile)
        async with _mcp_client() as client:
            response = await _rpc(client, "tools/list", claude.token)
        read_only = {
            tool["name"]: tool["annotations"]["readOnlyHint"]
            for tool in response.json()["result"]["tools"]
        }
        assert read_only == {
            "list_profiles": True,
            "list_tasks": True,
            "get_task": True,
            "list_events": True,
            "create_task": False,
            "update_task": False,
        }

    async def test_other_profiles_stay_hidden(self, connected, profile):
        """Neither a profile the user left out nor another user's is reachable."""
        left_out = ProfileFactory(user=profile.user)
        foreign = ProfileFactory(user=UserFactory())
        hidden = [TaskFactory(profile=p) for p in (left_out, foreign)]
        foreign_project = ProjectFactory(profile=foreign)
        mine = TaskFactory(profile=profile)
        claude = await connected(profile)

        listed = await claude.call("list_profiles")
        assert [p["id"] for p in listed["profiles"]] == [profile.id]
        tasks = await claude.call("list_tasks")
        assert [t["id"] for t in tasks["tasks"]] == [mine.id]
        for task in hidden:
            assert "not found" in await claude.error("get_task", task_id=task.id)
            assert "not found" in await claude.error(
                "update_task", task_id=task.id, title="x"
            )
            for tool in ("list_tasks", "list_events"):
                error = await claude.error(tool, profile_id=task.profile_id)
                assert "not shared" in error
            assert "not shared" in await claude.error(
                "create_task", title="x", profile_id=task.profile_id
            )
            assert "Parent task not found" in await claude.error(
                "create_task", title="x", parent_id=task.id
            )
        assert "Project not found" in await claude.error(
            "update_task", task_id=mine.id, project_id=foreign_project.id
        )

    async def test_admin_gets_only_their_own_data(self, connected, db_session):
        admin_profile = ProfileFactory(user=AdminUserFactory())
        foreign = TaskFactory(profile=ProfileFactory(user=UserFactory()))
        claude = await connected(admin_profile)
        assert (await claude.call("list_tasks"))["total"] == 0
        assert "not found" in await claude.error("get_task", task_id=foreign.id)


class TestReadingTasks:
    async def test_profiles_come_with_projects_and_local_time(self, connected, profile):
        project = ProjectFactory(profile=profile, name="House")
        ProjectFactory(profile=profile, archived=True)
        claude = await connected(profile)
        (info,) = (await claude.call("list_profiles"))["profiles"]
        assert info["projects"] == [{"id": project.id, "name": "House"}]
        assert info["timezone"] == "America/New_York"
        assert info["local_time"][-6:] in ("-05:00", "-04:00")

    async def test_filters(self, connected, profile):
        overdue = TaskFactory(
            profile=profile, title="Pay 50% deposit", due_date=date(2026, 1, 1)
        )
        later = TaskFactory(profile=profile, title="Later", due_date=date(2030, 1, 1))
        done = TaskFactory(profile=profile, title="Old", status=TaskStatus.DONE.value)
        claude = await connected(profile)

        async def ids(**arguments):
            page = await claude.call("list_tasks", **arguments)
            return [t["id"] for t in page["tasks"]]

        assert await ids() == [overdue.id, later.id]
        assert await ids(due_by="2026-06-01") == [overdue.id]
        assert await ids(status=["done"]) == [done.id]
        assert await ids(search="50%") == [overdue.id]
        assert await ids(search="%") == [overdue.id]
        assert await ids(limit=1, offset=1) == [later.id]
        assert (await claude.call("list_tasks", limit=1))["total"] == 2

    async def test_get_task_has_notes_and_subtasks(self, connected, profile):
        task = TaskFactory(profile=profile, notes="Call first")
        subtask = TaskFactory(profile=profile, parent=task)
        claude = await connected(profile)
        detail = await claude.call("get_task", task_id=task.id)
        assert detail["notes"] == "Call first"
        assert [s["id"] for s in detail["subtasks"]] == [subtask.id]


class TestChangingTasks:
    async def test_create_uses_the_only_profile(self, connected, profile, db_session):
        claude = await connected(profile)
        created = await claude.call(
            "create_task",
            title="Book dentist",
            priority="high",
            due_date="2027-01-08",
            due_time="09:30",
        )
        task = await db_session.get(Task, created["id"])
        assert task.profile_id == profile.id
        assert task.priority == TaskPriority.HIGH.value
        assert task.due_date == date(2027, 1, 8)
        assert task.due_time == time(9, 30)
        assert task.slug == "book-dentist"

    async def test_create_asks_which_of_several_profiles(self, connected, profile):
        other = ProfileFactory(user=profile.user)
        claude = await connected(profile, other)
        assert "profile_id" in await claude.error("create_task", title="x")
        created = await claude.call("create_task", title="x", profile_id=other.id)
        assert created["profile_id"] == other.id

    async def test_scheduling_sets_the_status(self, connected, profile):
        task = TaskFactory(profile=profile)
        claude = await connected(profile)
        updated = await claude.call(
            "update_task", task_id=task.id, scheduled_date="2027-01-08"
        )
        assert updated["status"] == "scheduled"
        assert updated["scheduled_date"] == "2027-01-08"
        assert "status scheduled" in await claude.error(
            "update_task", task_id=task.id, scheduled_date="2027-01-09", status="open"
        )

    async def test_complete_and_reopen(self, connected, profile):
        task = TaskFactory(profile=profile)
        claude = await connected(profile)
        done = await claude.call("update_task", task_id=task.id, status="done")
        assert done["status"] == "done"
        assert done["closed"]
        reopened = await claude.call("update_task", task_id=task.id, status="open")
        assert reopened["closed"] is None

    async def test_only_given_fields_change(self, connected, profile):
        task = TaskFactory(
            profile=profile, title="Keep", notes="Keep", due_date=date(2027, 1, 1)
        )
        claude = await connected(profile)
        updated = await claude.call(
            "update_task", task_id=task.id, priority="low", clear=["due_date"]
        )
        assert updated["title"] == "Keep"
        assert updated["notes"] == "Keep"
        assert updated["priority"] == "low"
        assert updated["due_date"] is None

    async def test_bad_changes_are_explained(self, connected, profile, db_session):
        task = TaskFactory(profile=profile, title="Same")
        claude = await connected(profile)
        assert "Nothing" in await claude.error("update_task", task_id=task.id)
        assert "cannot be empty" in await claude.error(
            "update_task", task_id=task.id, title="  "
        )
        assert "Both set and cleared" in await claude.error(
            "update_task", task_id=task.id, notes="x", clear=["notes"]
        )
        assert "own parent" in await claude.error(
            "update_task", task_id=task.id, parent_id=task.id
        )
        await db_session.refresh(task)
        assert task.title == "Same"


class TestEvents:
    @pytest.fixture(autouse=True)
    def fetcher(self, monkeypatch):
        fetcher = FakeFetcher()
        monkeypatch.setattr(tools, "get_ics_fetcher", lambda: fetcher)
        return fetcher

    async def test_events_in_local_time(self, connected, profile):
        CalendarConnectionFactory(profile=profile, name="Proton")
        claude = await connected(profile)
        result = await claude.call("list_events", first_day="2026-07-09")
        assert result["problems"] == []
        assert [(e["title"], e["start"], e["end"]) for e in result["events"]] == [
            ("All day thing", "2026-07-09", "2026-07-09"),
            (
                "Weekly standup",
                "2026-07-09T09:00:00-04:00",
                "2026-07-09T09:30:00-04:00",
            ),
            (
                "Timed meeting",
                "2026-07-09T14:00:00-04:00",
                "2026-07-09T15:00:00-04:00",
            ),
        ]

    async def test_the_feed_url_is_never_returned(self, connected, profile, fetcher):
        connection = CalendarConnectionFactory(profile=profile, name="Proton")
        fetcher.exc = RuntimeError(f"cannot reach {connection.url}")
        claude = await connected(profile)
        result = await claude.result("list_events")
        assert result["structuredContent"]["problems"] == [
            f"{profile.name}, Proton: fetch failed (RuntimeError)"
        ]
        assert connection.url not in str(result)

    async def test_multi_day_event_is_listed_once(self, connected, profile, fetcher):
        fetcher.body = (
            "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:x\nBEGIN:VEVENT\nUID:trip\n"
            "DTSTART;VALUE=DATE:20260709\nDTEND;VALUE=DATE:20260712\n"
            "SUMMARY:Trip\nEND:VEVENT\nEND:VCALENDAR\n"
        )
        CalendarConnectionFactory(profile=profile)
        claude = await connected(profile)
        result = await claude.call("list_events", first_day="2026-07-08", days=7)
        (event,) = result["events"]
        assert (event["start"], event["end"]) == ("2026-07-09", "2026-07-11")

    async def test_calendar_turned_off_is_skipped(
        self, connected, profile, fetcher, db_session
    ):
        profile.calendar_enabled = False
        CalendarConnectionFactory(profile=profile)
        claude = await connected(profile)
        result = await claude.call("list_events")
        assert result["events"] == []
        assert "turned off" in result["problems"][0]
        assert fetcher.calls == 0

    async def test_profile_without_a_time_zone_needs_one(self, connected, db_session):
        profile = ProfileFactory(user=UserFactory(), timezone=None)
        claude = await connected(profile)
        assert "pass timezone" in await claude.error("list_events")
        assert "Invalid timezone" in await claude.error("list_events", timezone="Mars")
        assert await claude.call("list_events", timezone="Europe/Paris")
