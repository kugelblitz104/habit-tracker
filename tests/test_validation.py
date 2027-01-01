"""Input validation: rejection of bad input (422 paths).

Boundary with test_edge_cases.py: this file covers input that IS rejected -
a 422 (or an explicit "either 4xx" ambiguous-boundary case) is the point.
test_edge_cases.py covers the opposite: unusual-but-valid input that's
accepted, plus degenerate (empty/huge) result sets. If you're adding a test
that asserts a 2xx happy path, it belongs there, not here.
"""

import pytest

from habit_tracker.constants import TrackerStatus
from habit_tracker.core.security import (
    create_access_token,
    create_reset_token,
    get_password_hash,
)
from tests.factories import (
    AdminUserFactory,
    HabitFactory,
    TaskFactory,
    TrackerFactory,
    UserFactory,
)


class TestEmailValidation:
    """Tests for email validation."""

    async def test_valid_email_format(self, client, db_session):
        """Valid email is accepted."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "validuser",
                "first_name": "Valid",
                "last_name": "User",
                "email": "valid@example.com",
                "plaintext_password": "Password123",
            },
        )
        assert response.status_code == 201

    async def test_invalid_email_missing_at_symbol(self, client, db_session):
        """Email without @ is rejected."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "invaliduser",
                "first_name": "Invalid",
                "last_name": "User",
                "email": "invalidemail.com",
                "plaintext_password": "Password123",
            },
        )
        assert response.status_code == 422

    async def test_invalid_email_missing_domain(self, client, db_session):
        """Email without domain is rejected."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "nodomain",
                "first_name": "No",
                "last_name": "Domain",
                "email": "user@",
                "plaintext_password": "Password123",
            },
        )
        assert response.status_code == 422

    async def test_invalid_email_special_characters(self, client, db_session):
        """Email with invalid characters is rejected."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "specialchar",
                "first_name": "Special",
                "last_name": "Char",
                "email": "user<script>@example.com",
                "plaintext_password": "Password123",
            },
        )
        assert response.status_code == 422


class TestColorValidation:
    """Tests for color format validation."""

    async def test_valid_hex_color_lowercase(self, client, db_session, login_as):
        """Lowercase hex color is accepted."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Color Test",
                "question": "Test?",
                "color": "#ff00ff",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 201

    async def test_valid_hex_color_uppercase(self, client, db_session, login_as):
        """Uppercase hex color is accepted."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Color Test",
                "question": "Test?",
                "color": "#FF00FF",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 201

    async def test_invalid_hex_color_no_hash(self, client, db_session, login_as):
        """Color without # is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Color Test",
                "question": "Test?",
                "color": "FF00FF",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_invalid_hex_color_wrong_length(self, client, db_session, login_as):
        """Color with wrong length is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Color Test",
                "question": "Test?",
                "color": "#FFF",  # Too short
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_invalid_hex_color_invalid_chars(self, client, db_session, login_as):
        """Color with invalid characters is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Color Test",
                "question": "Test?",
                "color": "#GGHHII",  # Invalid hex
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422


class TestNumericValidation:
    """Tests for numeric value validation."""

    async def test_negative_frequency_rejected(self, client, db_session, login_as):
        """Negative frequency is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Negative Freq",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": -1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_zero_frequency_rejected(self, client, db_session, login_as):
        """Zero frequency is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Zero Freq",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 0,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_negative_range_rejected(self, client, db_session, login_as):
        """Negative range is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Negative Range",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": -1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_zero_range_rejected(self, client, db_session, login_as):
        """Zero range is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Zero Range",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 0,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_negative_page_number_rejected(self, client, db_session, login_as):
        """Negative page number is rejected or handled."""
        admin = AdminUserFactory()
        await db_session.commit()

        await login_as(admin)

        response = await client.get("/users/?page=-1")
        # Should either return 422 or default to page 1
        assert response.status_code in [200, 422]


class TestNumericBoundaries:
    """Tests for numeric edge cases."""

    async def test_very_large_frequency(self, client, db_session, login_as):
        """Test habit with very large frequency."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Large Freq",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 999999,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code in [201, 422]

    async def test_very_large_range(self, client, db_session, login_as):
        """Test habit with very large range."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Large Range",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 999999,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code in [201, 422]


class TestStringLengthValidation:
    """Tests for string length validation."""

    async def test_empty_habit_name_rejected(self, client, db_session, login_as):
        """Empty habit name is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_empty_username_rejected(self, client, db_session):
        """Empty username is rejected."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "",
                "first_name": "Empty",
                "last_name": "Username",
                "email": "empty@example.com",
                "plaintext_password": "Password123",
            },
        )
        assert response.status_code == 422

    async def test_whitespace_only_name_rejected(self, client, db_session, login_as):
        """Whitespace-only name is rejected or trimmed."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "   ",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code in [201, 422]  # Depends on whitespace handling


class TestStringBoundaries:
    """Tests for string edge cases."""

    async def test_very_long_habit_name(self, client, db_session, login_as):
        """Test habit with very long name."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        long_name = "A" * 1000
        response = await client.post(
            "/habits/",
            json={
                "name": long_name,
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        # Should either succeed or return 422 for max length
        assert response.status_code in [201, 422]

    async def test_very_long_question(self, client, db_session, login_as):
        """Test habit with very long question."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        long_question = "Q" * 1000 + "?"
        response = await client.post(
            "/habits/",
            json={
                "name": "Test Habit",
                "question": long_question,
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code in [201, 422]

    async def test_unicode_in_habit_name(self, client, db_session, login_as):
        """Test habit with unicode characters."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "习惯 🎯 Привычка",
                "question": "完成了吗？",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 201
        assert "习惯" in response.json()["name"]

    async def test_special_characters_in_name(self, client, db_session, login_as):
        """Test habit with special characters."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Test & Test <> Test",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 201


class TestRequiredFieldValidation:
    """Tests for required field validation."""

    async def test_missing_habit_name_rejected(self, client, db_session, login_as):
        """Missing habit name is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_create_habit_requires_profile_id(self, client, db_session, login_as):
        """profile_id is required on create - no implicit default profile."""
        user = UserFactory()
        await db_session.commit()
        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Test Habit",
                "question": "Test?",
                "color": "#000000",
                "frequency": 1,
                "range": 1,
            },
        )
        assert response.status_code == 422

    async def test_missing_user_email_rejected(self, client, db_session):
        """Missing email is rejected."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "noemail",
                "first_name": "No",
                "last_name": "Email",
                "plaintext_password": "Password123",
            },
        )
        assert response.status_code == 422

    async def test_missing_password_rejected(self, client, db_session):
        """Missing password is rejected."""
        response = await client.post(
            "/auth/register",
            json={
                "username": "nopassword",
                "first_name": "No",
                "last_name": "Password",
                "email": "nopassword@example.com",
            },
        )
        assert response.status_code == 422

    async def test_missing_tracker_habit_id_rejected(
        self, client, db_session, login_as
    ):
        """Missing tracker habit_id is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/trackers/",
            json={
                "dated": "2024-01-01",
                "status": TrackerStatus.COMPLETED,
            },
        )
        assert response.status_code == 422


class TestTypeValidation:
    """Tests for type validation."""

    async def test_string_for_integer_rejected(self, client, db_session, login_as):
        """String where integer expected is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": "Type Test",
                "question": "Test?",
                "color": "#FF0000",
                "frequency": "one",  # Should be int
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        assert response.status_code == 422

    async def test_integer_for_string_handled(self, client, db_session, login_as):
        """Integer where string expected is handled."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/habits/",
            json={
                "name": 12345,  # Integer where string expected
                "question": "Test?",
                "color": "#FF0000",
                "frequency": 1,
                "range": 1,
                "profile_id": user.profiles[0].id,
            },
        )
        # May be converted to string or rejected
        assert response.status_code in [201, 422]

    async def test_invalid_date_format_rejected(self, client, db_session, login_as):
        """Invalid date format is rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/trackers/",
            json={
                "habit_id": habit.id,
                "dated": "01-01-2024",  # Wrong format
                "status": TrackerStatus.COMPLETED,
            },
        )
        assert response.status_code == 422


class TestHabitUpdateValidation:
    """HabitUpdate previously had no field validators at all - PATCH accepted
    garbage that HabitCreate would have rejected. These lock in parity."""

    async def test_invalid_hex_color_rejected(self, client, db_session, login_as):
        """PATCH with a non-hex color is rejected, not persisted."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"color": "not-a-color"},
        )
        assert response.status_code == 422

    async def test_negative_frequency_rejected(self, client, db_session, login_as):
        """PATCH with a negative frequency is rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"frequency": -5},
        )
        assert response.status_code == 422

    async def test_zero_range_rejected(self, client, db_session, login_as):
        """PATCH with a zero range is rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"range": 0},
        )
        assert response.status_code == 422

    async def test_whitespace_only_name_rejected(self, client, db_session, login_as):
        """PATCH with a whitespace-only name is rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"name": "   "},
        )
        assert response.status_code == 422

    async def test_null_name_rejected(self, client, db_session, login_as):
        """PATCH with an explicit null name is rejected (name is NOT NULL) -
        previously this returned 200 then hit a NOT NULL violation at
        commit."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"name": None},
        )
        assert response.status_code == 422

    async def test_null_color_rejected(self, client, db_session, login_as):
        """PATCH with an explicit null color is rejected (color is NOT NULL)."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"color": None},
        )
        assert response.status_code == 422

    async def test_null_category_accepted(self, client, db_session, login_as):
        """Null category is still accepted - it's nullable in the DB, so an
        explicit null clears it rather than being rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user, category="Health")
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/habits/{habit.id}",
            json={"category": None},
        )
        assert response.status_code == 200
        assert response.json()["category"] is None


class TestTrackerUpdateValidation:
    """TrackerUpdate previously had no field validators at all - PATCH
    accepted any integer status."""

    async def test_invalid_status_rejected(self, client, db_session, login_as):
        """PATCH with a status outside TrackerStatus is rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        tracker = TrackerFactory(habit=habit)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/trackers/{tracker.id}",
            json={"status": 99},
        )
        assert response.status_code == 422

    async def test_null_status_rejected(self, client, db_session, login_as):
        """PATCH with an explicit null status is rejected (status is NOT
        NULL)."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        tracker = TrackerFactory(habit=habit)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/trackers/{tracker.id}",
            json={"status": None},
        )
        assert response.status_code == 422

    async def test_null_dated_rejected(self, client, db_session, login_as):
        """PATCH with an explicit null dated is rejected (dated is NOT
        NULL)."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        tracker = TrackerFactory(habit=habit)
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/trackers/{tracker.id}",
            json={"dated": None},
        )
        assert response.status_code == 422

    async def test_null_note_accepted(self, client, db_session, login_as):
        """Null note is still accepted - it's nullable in the DB, so an
        explicit null clears it rather than being rejected."""
        user = UserFactory()
        await db_session.commit()

        habit = HabitFactory(user=user)
        await db_session.commit()

        tracker = TrackerFactory(habit=habit, note="Some note")
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/trackers/{tracker.id}",
            json={"note": None},
        )
        assert response.status_code == 200
        assert response.json()["note"] is None


class TestInvalidIds:
    """Tests for invalid ID handling."""

    async def test_get_habit_with_string_id(self, client, db_session, login_as):
        """Test get habit with string ID."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.get("/habits/not-a-number")
        assert response.status_code == 422

    async def test_get_user_with_negative_id(self, client, db_session, login_as):
        """Test get user with negative ID."""
        admin = AdminUserFactory()
        await db_session.commit()

        await login_as(admin)

        response = await client.get("/users/-1")
        assert response.status_code in [404, 422]

    async def test_get_tracker_with_zero_id(self, client, db_session, login_as):
        """Test get tracker with zero ID."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.get("/trackers/0")
        assert response.status_code in [404, 422]


class TestExternalLinkValidation:
    """Rejection of bad values in a task's external-link triple
    (`source` / `external_ref` / `external_url`).

    `external_url` is rendered into an `href` by the client, so a value with no
    http(s) scheme is rejected rather than stored. `source` names the provider
    that produced the link; NULL (a link with no provider behind it) is valid
    and lives in test_edge_cases.py.
    """

    async def test_external_url_without_scheme_rejected(
        self, client, db_session, login_as
    ):
        """A scheme-less URL is rejected - it would render as a relative href."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/tasks/",
            json={
                "profile_id": user.profiles[0].id,
                "title": "Review the spec",
                "external_ref": "PROJ-412",
                "external_url": "dev.azure.com/org/proj/_workitems/edit/412",
            },
        )
        assert response.status_code == 422

    async def test_javascript_scheme_external_url_rejected(
        self, client, db_session, login_as
    ):
        """A javascript: URL is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/tasks/",
            json={
                "profile_id": user.profiles[0].id,
                "title": "Review the spec",
                "external_ref": "PROJ-412",
                "external_url": "javascript:alert(1)",
            },
        )
        assert response.status_code == 422

    async def test_unknown_source_rejected(self, client, db_session, login_as):
        """A source outside the known providers is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/tasks/",
            json={
                "profile_id": user.profiles[0].id,
                "title": "Review the spec",
                "source": "jira",
                "external_ref": "PROJ-412",
                "external_url": "https://example.atlassian.net/browse/PROJ-412",
            },
        )
        assert response.status_code == 422

    async def test_update_external_url_without_scheme_rejected(
        self, client, db_session, login_as
    ):
        """PATCH is validated the same way as create."""
        user = UserFactory()
        await db_session.commit()

        task = TaskFactory(profile=user.profiles[0])
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/tasks/{task.id}",
            json={"external_url": "example.com/browse/PROJ-412"},
        )
        assert response.status_code == 422

    async def test_update_unknown_source_rejected(self, client, db_session, login_as):
        """PATCH with an unknown source is rejected."""
        user = UserFactory()
        await db_session.commit()

        task = TaskFactory(profile=user.profiles[0])
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/tasks/{task.id}",
            json={"source": "gitlab"},
        )
        assert response.status_code == 422


class TestRetiredTaskStatus:
    """Status 9 ("unclear") was merged into NEEDS_INFO (4) and is no longer a
    valid TaskStatus, so it is rejected everywhere a status can be written.

    Leaving 9 writable is what would make reissuing it for a future status
    unsafe, so these tests are the guard on that: they must fail if anyone
    re-adds the member without also re-migrating the column.
    """

    async def test_create_with_retired_status_rejected(
        self, client, db_session, login_as
    ):
        """POST with the retired status 9 is rejected."""
        user = UserFactory()
        await db_session.commit()

        await login_as(user)

        response = await client.post(
            "/tasks/",
            json={
                "profile_id": user.profiles[0].id,
                "title": "Clarify the acceptance criteria",
                "status": 9,
            },
        )
        assert response.status_code == 422

    async def test_update_to_retired_status_rejected(
        self, client, db_session, login_as
    ):
        """PATCH to the retired status 9 is rejected."""
        user = UserFactory()
        await db_session.commit()

        task = TaskFactory(profile=user.profiles[0])
        await db_session.commit()

        await login_as(user)

        response = await client.patch(
            f"/tasks/{task.id}",
            json={"status": 9},
        )
        assert response.status_code == 422


class TestReminderValidation:
    """Offsets: 0..40320 minutes, no duplicates, at most 5. Timezone: an IANA
    name. The same rules apply to the profile defaults and per-task lists."""

    BAD_OFFSETS = (
        [-1],
        [40321],
        [15, 15],
        [1, 2, 3, 4, 5, 6],
    )

    async def test_profile_rejects_bad_offsets(self, client, db_session, login_as):
        user = UserFactory()
        await db_session.commit()
        await login_as(user)

        for offsets in self.BAD_OFFSETS:
            for field in (
                "task_due_reminder_offsets",
                "task_scheduled_reminder_offsets",
            ):
                response = await client.post(
                    "/profiles/", json={"name": "Work", field: offsets}
                )
                assert response.status_code == 422, (field, offsets)

    async def test_profile_accepts_the_limits(self, client, db_session, login_as):
        user = UserFactory()
        await db_session.commit()
        await login_as(user)

        response = await client.post(
            "/profiles/",
            json={"name": "Work", "task_due_reminder_offsets": [0, 40320, 1, 2, 3]},
        )
        assert response.status_code == 201

    async def test_profile_rejects_unknown_timezone(self, client, db_session, login_as):
        user = UserFactory()
        await db_session.commit()
        await login_as(user)

        for bad in ("Mars/Olympus", ""):
            response = await client.post(
                "/profiles/", json={"name": "Work", "timezone": bad}
            )
            assert response.status_code == 422, bad

    async def test_task_rejects_bad_offsets(self, client, db_session, login_as):
        user = UserFactory()
        await db_session.commit()
        task = TaskFactory(profile=user.profiles[0])
        await db_session.commit()
        await login_as(user)

        for offsets in self.BAD_OFFSETS:
            for field in ("due_reminder_offsets", "scheduled_reminder_offsets"):
                created = await client.post(
                    "/tasks/",
                    json={
                        "profile_id": user.profiles[0].id,
                        "title": "T",
                        field: offsets,
                    },
                )
                assert created.status_code == 422, (field, offsets)
                patched = await client.patch(f"/tasks/{task.id}", json={field: offsets})
                assert patched.status_code == 422, (field, offsets)

    async def test_profile_patch_rejects_bad_offsets(
        self, client, db_session, login_as
    ):
        user = UserFactory()
        await db_session.commit()
        profile_id = user.profiles[0].id
        await login_as(user)

        for offsets in self.BAD_OFFSETS:
            for field in (
                "task_due_reminder_offsets",
                "task_scheduled_reminder_offsets",
            ):
                response = await client.patch(
                    f"/profiles/{profile_id}", json={field: offsets}
                )
                assert response.status_code == 422, (field, offsets)

    async def test_profile_patch_rejects_bad_timezone(
        self, client, db_session, login_as
    ):
        user = UserFactory()
        await db_session.commit()
        profile_id = user.profiles[0].id
        await login_as(user)

        for bad in ("Mars/Olympus", "", "europe/paris"):
            response = await client.patch(
                f"/profiles/{profile_id}", json={"timezone": bad}
            )
            assert response.status_code == 422, bad

    async def test_profile_with_stored_invalid_reminder_settings_still_reads(
        self, client, db_session, login_as
    ):
        """A restored backup can store values the API would reject; reads must
        not re-validate them."""
        user = UserFactory()
        await db_session.commit()
        profile = user.profiles[0]
        profile.task_due_reminder_offsets = [-1]
        profile.task_scheduled_reminder_offsets = [15, 15]
        profile.timezone = "Mars/Olympus"
        await db_session.commit()
        await login_as(user)

        response = await client.get(f"/profiles/{profile.id}")
        assert response.status_code == 200


class TestNewPasswordRules:
    """Sign-up, password change and reset enforce the same rules."""

    BAD = (
        pytest.param("Short1", "at least 8 characters", id="short"),
        pytest.param("password123", "an uppercase letter", id="no uppercase"),
        pytest.param("PASSWORD123", "a lowercase letter", id="no lowercase"),
        pytest.param("Passwordabc", "a number", id="no number"),
        pytest.param("Pass1" + "a" * 68, "at most 72 bytes", id="73 bytes"),
        # 38 characters, 73 bytes.
        pytest.param("Pa1" + "é" * 35, "at most 72 bytes", id="73 bytes, accents"),
    )

    @staticmethod
    async def _set_password(client, user, route, password):
        profile = {
            "username": "newname",
            "first_name": "New",
            "last_name": "Name",
            "email": "newname@example.com",
            "plaintext_password": password,
        }
        if route == "register":
            return await client.post("/auth/register", json=profile)
        if route == "reset":
            token = create_reset_token(data={"sub": str(user.id)})
            return await client.post(
                "/auth/reset-password", json={"token": token, "new_password": password}
            )
        headers = {
            "Authorization": f"Bearer {create_access_token(data={'sub': str(user.id)})}"
        }
        if route == "put":
            return await client.put(f"/users/{user.id}", json=profile, headers=headers)
        return await client.patch(
            f"/users/{user.id}", json={"plaintext_password": password}, headers=headers
        )

    @pytest.mark.parametrize("route", ["register", "put", "patch", "reset"])
    @pytest.mark.parametrize(("password", "reason"), BAD)
    async def test_rejected(self, client, db_session, route, password, reason):
        user = UserFactory()
        await db_session.commit()

        response = await self._set_password(client, user, route, password)

        assert response.status_code == 422
        assert reason in response.json()["detail"][0]["msg"]

    @pytest.mark.parametrize("route", ["register", "put", "patch", "reset"])
    async def test_72_bytes_accepted(self, client, db_session, route):
        user = UserFactory()
        await db_session.commit()

        response = await self._set_password(client, user, route, "Pass1" + "a" * 67)

        assert response.status_code in (200, 201)

    async def test_sign_in_accepts_a_password_the_rules_refuse(
        self, client, db_session
    ):
        """Accounts from before these rules keep their password."""
        password = "x" * 100
        user = UserFactory(password_hash=get_password_hash(password))
        await db_session.commit()

        response = await client.post(
            "/auth/login", data={"username": user.username, "password": password}
        )

        assert response.status_code == 200
