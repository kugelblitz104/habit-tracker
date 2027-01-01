from datetime import date, datetime, time

from sqlalchemy import (
    ARRAY,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from habit_tracker.constants import TaskStatus, TimeEntryKind, TrackerStatus
from habit_tracker.core.clock import utc_now


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(
        String, unique=True, index=True, nullable=False
    )
    first_name: Mapped[str] = mapped_column(String, nullable=False)
    last_name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    token_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profiles: Mapped[list["Profile"]] = relationship(
        "Profile", back_populates="user", cascade="all, delete-orphan", lazy="select"
    )


class UserSession(Base):
    """One sign-in on one device. `/auth/logout` deletes it."""

    __tablename__ = "user_session"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    expires_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class OAuthClient(Base):
    """An app that registered itself to connect, such as Claude. Registering
    gives it no access; that takes an `AppConnection`."""

    __tablename__ = "oauth_client"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    # Chosen by the app, so not proof of who it is.
    name: Mapped[str] = mapped_column(String, nullable=False)
    # Its registration as JSON, encrypted because it can hold a client secret.
    registration: Mapped[str] = mapped_column(Text, nullable=False)
    last_used_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )


class AppRequest(Base):
    """An app waiting for a user to approve it. Once approved, it holds the hash
    of the code that the app exchanges for tokens, which deletes the row."""

    __tablename__ = "app_request"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    client_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("oauth_client.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    redirect_uri: Mapped[str] = mapped_column(String, nullable=False)
    redirect_uri_explicit: Mapped[bool] = mapped_column(Boolean, nullable=False)
    state: Mapped[str | None] = mapped_column(String, nullable=True)
    code_challenge: Mapped[str] = mapped_column(String, nullable=False)
    expires_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # Set on approval.
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=True, index=True
    )
    profile_ids: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, nullable=False
    )
    code_hash: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)

    client: Mapped["OAuthClient"] = relationship(
        "OAuthClient", lazy="joined", innerjoin=True
    )


class AppConnection(Base):
    """An app the user connected, limited to the profiles they picked. Its tokens
    carry the row's id, so deleting the row revokes them."""

    __tablename__ = "app_connection"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("oauth_client.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    profile_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    refresh_hash: Mapped[str] = mapped_column(String, nullable=False)
    previous_refresh_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    refreshed_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )

    client: Mapped["OAuthClient"] = relationship(
        "OAuthClient", lazy="joined", innerjoin=True
    )


class Profile(Base):
    __tablename__ = "profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    color_start: Mapped[str] = mapped_column(String, default="#e0763f", nullable=False)
    color_end: Mapped[str] = mapped_column(String, default="#c14e6a", nullable=False)
    habits_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    countdowns_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    insights_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    calendar_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    publish_to_azure: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    default_landing: Mapped[str] = mapped_column(
        String, default="today", nullable=False
    )
    week_start_monday: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    use_habit_color_accent: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # Per-profile pomodoro timer defaults (minutes, and pomodoros before a long
    # break). The frontend timer reads these; individual runs may still override.
    pomodoro_work_minutes: Mapped[int] = mapped_column(
        Integer, default=25, nullable=False
    )
    pomodoro_break_minutes: Mapped[int] = mapped_column(
        Integer, default=5, nullable=False
    )
    pomodoro_long_break_minutes: Mapped[int] = mapped_column(
        Integer, default=15, nullable=False
    )
    pomodoro_cycles: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    # Whether the estimated-effort field is shown on tasks in this profile.
    show_estimated_effort: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # Daily journal, opt-in per profile.
    journal_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # Wall-clock reminder time, compared against the browser's local clock.
    journal_prompt_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    # The user's own writing prompt, rendered above the editor.
    journal_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Whether the fixed second prompt is shown.
    journal_gratitude_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    # Reconciliation windows: how long is "too long" for each of that page's
    # queues. Nullable with NO default on purpose - null means "use the
    # client's default", so each default is written in exactly one place.
    reconciliation_stale_task_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    reconciliation_stale_project_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    reconciliation_stale_habit_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    # Web Push reminders (services/notifications.py). One opt-in switch per
    # trigger; off overrides every per-entity setting of that trigger.
    notify_task_due: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    notify_task_scheduled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    notify_habits: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    notify_countdowns: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    notify_journal: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Minutes before a task's due / scheduled instant to remind, for tasks
    # that do not carry their own list (Task.due_reminder_offsets).
    task_due_reminder_offsets: Mapped[list[int]] = mapped_column(
        ARRAY(Integer),
        default=lambda: [60, 15],
        server_default="{60,15}",
        nullable=False,
    )
    task_scheduled_reminder_offsets: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, server_default="{}", nullable=False
    )
    # The time of day a date-only task (or countdown) is treated as due. NOT
    # NULL, unlike the reconciliation windows: the server computes from it.
    task_reminder_default_time: Mapped[time] = mapped_column(
        Time, default=time(9, 0), server_default="09:00:00", nullable=False
    )
    # IANA zone the reminders are computed in, reported by the client. Null
    # until the client first reports one, and nothing fires until then.
    timezone: Mapped[str | None] = mapped_column(String, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    user: Mapped["User"] = relationship(
        "User", back_populates="profiles", lazy="select"
    )
    habits: Mapped[list["Habit"]] = relationship(
        "Habit", back_populates="profile", cascade="all, delete-orphan", lazy="select"
    )
    projects: Mapped[list["Project"]] = relationship(
        "Project",
        back_populates="profile",
        cascade="all, delete-orphan",
        lazy="select",
    )
    tasks: Mapped[list["Task"]] = relationship(
        "Task", back_populates="profile", cascade="all, delete-orphan", lazy="select"
    )
    calendar_connections: Mapped[list["CalendarConnection"]] = relationship(
        "CalendarConnection",
        back_populates="profile",
        cascade="all, delete-orphan",
        lazy="select",
    )
    time_entries: Mapped[list["TimeEntry"]] = relationship(
        "TimeEntry",
        back_populates="profile",
        cascade="all, delete-orphan",
        lazy="select",
    )
    integration_connections: Mapped[list["IntegrationConnection"]] = relationship(
        "IntegrationConnection",
        back_populates="profile",
        cascade="all, delete-orphan",
        lazy="select",
    )

    # Constraints
    __table_args__ = (
        # Ensure profile names are unique per user
        UniqueConstraint("user_id", "name", name="uix_profile_user_name"),
    )


class Habit(Base):
    __tablename__ = "habit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    # URL slug derived from `name` - see Task.slug and core/slugs.py.
    slug: Mapped[str] = mapped_column(String, nullable=False, index=True)
    question: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str | None] = mapped_column(String, default=None, nullable=True)
    color: Mapped[str] = mapped_column(String, nullable=False)
    frequency: Mapped[int] = mapped_column(Integer, nullable=False)
    range: Mapped[int] = mapped_column(Integer, nullable=False)
    reminder: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, default=None, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, index=True
    )
    # Wall-clock reminder time. `reminder` stays the on/off switch.
    reminder_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    # Weekday mask, bit 0 = Monday ... bit 6 = Sunday (date.weekday()).
    reminder_days: Mapped[int] = mapped_column(
        Integer, default=127, server_default="127", nullable=False
    )

    # Relationships
    profile: Mapped["Profile"] = relationship(
        "Profile", back_populates="habits", lazy="select"
    )
    trackers: Mapped[list["Tracker"]] = relationship(
        "Tracker", back_populates="habit", cascade="all, delete-orphan", lazy="select"
    )


class Project(Base):
    __tablename__ = "project"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    # URL slug derived from `name` - see Task.slug and core/slugs.py.
    slug: Mapped[str] = mapped_column(String, nullable=False, index=True)
    color: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, default=None, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship(
        "Profile", back_populates="projects", lazy="select"
    )
    # Tasks are not deleted with their project - the DB sets task.project_id
    # to NULL (ON DELETE SET NULL), so no delete-orphan cascade here
    tasks: Mapped[list["Task"]] = relationship(
        "Task", back_populates="project", passive_deletes=True, lazy="select"
    )
    # Adhoc time entries attached directly to the project. Also detached (not
    # deleted) when the project is removed (ON DELETE SET NULL).
    time_entries: Mapped[list["TimeEntry"]] = relationship(
        "TimeEntry", back_populates="project", passive_deletes=True, lazy="select"
    )


class CalendarConnection(Base):
    __tablename__ = "calendar_connection"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    color: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    provider: Mapped[str | None] = mapped_column(String, default=None, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # ICS feed cache - internal, never exposed via the API
    cached_ics: Mapped[str | None] = mapped_column(Text, default=None, nullable=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    etag: Mapped[str | None] = mapped_column(String, default=None, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, default=None, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship(
        "Profile", back_populates="calendar_connections", lazy="select"
    )


class IntegrationConnection(Base):
    """A per-profile connection to an external task tracker (Azure DevOps or
    GitHub), authenticated with a user-supplied PAT stored encrypted. Which
    provider-specific columns are used depends on `provider`:
    - azure_devops: `organization` + `project` (required), `work_item_type`
      (optional publish type, defaults to "Task"), `base_url` (optional host
      root for on-prem Azure DevOps Server / TFS; defaults to the public cloud
      `https://dev.azure.com`).
    - github: `default_repo` ("owner/repo", the publish target; reading assigned
      issues needs no repo).
    """

    __tablename__ = "integration_connection"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    # Fernet-encrypted PAT - internal, never exposed via the API.
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)
    # Azure DevOps: organization + project. GitHub: unused.
    organization: Mapped[str | None] = mapped_column(String, nullable=True)
    project: Mapped[str | None] = mapped_column(String, nullable=True)
    work_item_type: Mapped[str | None] = mapped_column(String, nullable=True)
    # Azure DevOps: optional host root for on-prem Azure DevOps Server / TFS
    # (e.g. "https://tfs.example.com"); NULL means the public cloud. GitHub: unused.
    base_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # GitHub: "owner/repo" publish target. Azure DevOps: unused.
    default_repo: Mapped[str | None] = mapped_column(String, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, default=None, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship(
        "Profile", back_populates="integration_connections", lazy="select"
    )

    @property
    def has_token(self) -> bool:
        """Whether a PAT is stored (surfaced by the API; the token never is)."""
        return bool(self.encrypted_token)


class Task(Base):
    __tablename__ = "task"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("project.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Self-referential parent for subtasks - ONE level deep only (a subtask
    # can never itself have subtasks; enforced in the router, not the DB).
    # Deleting a parent deletes its subtasks (ON DELETE CASCADE).
    parent_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("task.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    # URL slug derived from `title`, unique per profile, re-derived whenever the
    # title changes. NOT NULL like `title` itself, since it is a function of it -
    # core/slugs.slugify always yields a slug, falling back to "task" for a title
    # whose own characters can't produce one.
    # Indexed but NOT unique - see core/slugs.allocate_slug for why.
    slug: Mapped[str] = mapped_column(String, nullable=False, index=True)
    notes: Mapped[str | None] = mapped_column(Text, default=None, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    scheduled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    scheduled_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    status: Mapped[int] = mapped_column(
        Integer, default=TaskStatus.OPEN, nullable=False
    )
    block_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    # External work-item link. `source` is the provider ("azure_devops" /
    # "github") or NULL for tasks with no external origin; `external_ref` is the
    # human key (e.g. "AB#2841", "owner/repo#42"); `external_url` deep-links to
    # the item. The unique constraint below makes sync idempotent (re-syncing an
    # already-imported item is a no-op) without blocking multiple purely-local
    # tasks, since NULLs compare distinct in Postgres.
    source: Mapped[str | None] = mapped_column(String, nullable=True)
    external_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    external_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # Estimated level of effort in minutes (est-vs-actual against time entries).
    estimated_effort: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Manual display order among siblings (ascending). Used for drag-to-reorder
    # subtasks; ties (and never-reordered tasks, all 0) fall back to created_date.
    sort_order: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, index=True
    )
    # Per-task reminder offsets (minutes before). Null = the profile's default
    # list, [] = no reminders for that date on this task.
    due_reminder_offsets: Mapped[list[int] | None] = mapped_column(
        ARRAY(Integer), nullable=True
    )
    scheduled_reminder_offsets: Mapped[list[int] | None] = mapped_column(
        ARRAY(Integer), nullable=True
    )

    # Relationships
    profile: Mapped["Profile"] = relationship(
        "Profile", back_populates="tasks", lazy="select"
    )
    project: Mapped["Project | None"] = relationship(
        "Project", back_populates="tasks", lazy="select"
    )
    # Subtask deletion rides on the DB's ON DELETE CASCADE (passive_deletes),
    # so the ORM never needs to load children to delete a parent
    subtasks: Mapped[list["Task"]] = relationship(
        "Task",
        back_populates="parent",
        passive_deletes=True,
        lazy="select",
    )
    parent: Mapped["Task | None"] = relationship(
        "Task", back_populates="subtasks", remote_side="Task.id", lazy="select"
    )
    # Time entries ride on the DB's ON DELETE CASCADE (passive_deletes), so
    # deleting a task never needs to load its entries first
    time_entries: Mapped[list["TimeEntry"]] = relationship(
        "TimeEntry",
        back_populates="task",
        passive_deletes=True,
        lazy="select",
    )

    # Constraints
    __table_args__ = (
        # One task per (profile, provider, external ref) so re-syncing an
        # imported item never duplicates it. Purely-local tasks have NULL
        # source/external_ref, which Postgres treats as distinct, so this never
        # constrains manually-created tasks.
        UniqueConstraint(
            "profile_id",
            "source",
            "external_ref",
            name="uix_task_profile_source_external_ref",
        ),
    )


class TimeEntry(Base):
    __tablename__ = "time_entry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Nullable so a timer can run untethered to any task; deleting the task
    # deletes its time entries (ON DELETE CASCADE).
    task_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("task.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    # Direct project attachment for "adhoc" work not tied to a task. Mutually
    # exclusive with task_id (a task-attached entry's project is derived from
    # its task). Deleting the project just detaches (ON DELETE SET NULL).
    project_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("project.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    kind: Mapped[int] = mapped_column(
        Integer, default=TimeEntryKind.STOPWATCH, nullable=False
    )
    # Optional free-text label ("Standup", "Code review", …); autofilled from
    # recent entries in the UI.
    label: Mapped[str | None] = mapped_column(String, default=None, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    # Null while the timer is running; set when stopped.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Elapsed seconds, computed on stop; null while running.
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, default=None, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship(
        "Profile", back_populates="time_entries", lazy="select"
    )
    task: Mapped["Task | None"] = relationship(
        "Task", back_populates="time_entries", lazy="select"
    )
    project: Mapped["Project | None"] = relationship(
        "Project", back_populates="time_entries", lazy="select"
    )


class Tracker(Base):
    __tablename__ = "tracker"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    habit_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("habit.id", ondelete="CASCADE"), nullable=False
    )
    dated: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)
    status: Mapped[int] = mapped_column(
        Integer, default=TrackerStatus.COMPLETED, nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    habit: Mapped["Habit"] = relationship(
        "Habit", back_populates="trackers", lazy="select"
    )

    # Constraints
    __table_args__ = (
        # Ensure one tracker per habit per date
        UniqueConstraint("habit_id", "dated", name="uix_habit_dated"),
    )


class Countdown(Base):
    __tablename__ = "countdown"
    __table_args__ = (
        # Named explicitly: the default "ix_<table>_<column>" pattern would
        # collide with countdown_category's own id index (both compute to
        # ix_countdown_category_id).
        Index("ix_countdown_category_id_fk", "category_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Optional link to a task. A countdown is a first-class entity: it can stand
    # alone (no task) or reference one for context/navigation. Deleting the task
    # unlinks the countdown (SET NULL) rather than deleting it, since its target
    # date is its own.
    task_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("task.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    # The countdown's own target (prefilled from a linked task's due date, then
    # independent). Date is required; time is optional (date-only = end of day).
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    target_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    # The category record this countdown belongs to. The client selects it by id
    # on write; the server validates that id belongs to the countdown's own
    # profile. SET NULL so deleting a group keeps its countdowns.
    category_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("countdown_category.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Recurrence: none/weekly/monthly/yearly. target_date is the anchor; the next
    # occurrence is derived from it (birthdays roll to next year, bills to next
    # month) — no server-side rollover job.
    repeat: Mapped[str] = mapped_column(String, default="none", nullable=False)
    # Opt-in: show the Nth occurrence for a recurring countdown (e.g. "26th
    # birthday"), derived client-side from the anchor.
    show_occurrence: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # When set, the countdown is retired: it stays in the profile but is absent
    # from the default list. NULL means live.
    archived_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship("Profile", lazy="select")
    task: Mapped["Task | None"] = relationship("Task", lazy="select")


class CountdownCategory(Base):
    __tablename__ = "countdown_category"
    __table_args__ = (
        UniqueConstraint(
            "profile_id", "name", name="uix_countdown_category_profile_name"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    # Optional accent for the group; unset renders as the faint default.
    color: Mapped[str | None] = mapped_column(String, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship("Profile", lazy="select")


class JournalEntry(Base):
    __tablename__ = "journal_entry"
    __table_args__ = (
        UniqueConstraint("profile_id", "entry_date", name="uq_journal_profile_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # A calendar day, never an instant. Never timezone-shifted, for the same
    # reason as task.due_date and tracker.dated.
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Answers a fixed second prompt, kept its own column rather than folded
    # into body so it stays separately queryable.
    gratitude: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A DayQuality value. Stored as text rather than an enum type so adding
    # a quality needs no migration. Nullable because imported history may
    # not carry one.
    day_quality: Mapped[str | None] = mapped_column(String, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
    updated_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    profile: Mapped["Profile"] = relationship("Profile", lazy="select")


class ScheduledNotification(Base):
    """The next Web Push reminder one entity is due to send.

    One row per entity (a task's row covers both its due and its scheduled
    date), holding only the next instant. services/notifications.py is the only
    writer: it recomputes the row from the entity on every relevant write and
    after every send, and deletes it when nothing is left to fire, so no column
    is ever null. `entity_id` is polymorphic and so cannot be a foreign key;
    only `profile_id` cascades, and a row whose entity is gone is removed the
    next time it comes due.
    """

    __tablename__ = "scheduled_notification"
    __table_args__ = (
        UniqueConstraint(
            "entity_type", "entity_id", name="uq_scheduled_notification_entity"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # "task" | "habit" | "countdown" | "profile" (the journal reminder). Plain
    # text, so a new entity type needs no migration.
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # Naive UTC, like every stored instant.
    fire_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class PushSubscription(Base):
    """One browser's Web Push endpoint for one profile.

    `endpoint` is the push service URL the browser handed out; `p256dh` and
    `auth` are its public key and auth secret (base64url), used to encrypt the
    payload so the push service cannot read it. A browser used with two
    profiles holds one row per profile.
    """

    __tablename__ = "push_subscription"
    __table_args__ = (
        UniqueConstraint(
            "profile_id", "endpoint", name="uq_push_subscription_profile_endpoint"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(String, nullable=False)
    auth: Mapped[str] = mapped_column(String, nullable=False)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )
