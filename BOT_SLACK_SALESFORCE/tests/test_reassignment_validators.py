import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

try:
    from BOT_SLACK_SALESFORCE.services import reassignment
    from BOT_SLACK_SALESFORCE.services.reassignment import (
        _filter_tasks_within_type_window,
        _find_non_sdr_owner_candidate,
        _has_not_started_prospecting_and_meeting,
        _non_sdr_validation_rejection_reason,
        _normalize_email,
    )
except ImportError:
    from services import reassignment
    from services.reassignment import (
        _filter_tasks_within_type_window,
        _find_non_sdr_owner_candidate,
        _has_not_started_prospecting_and_meeting,
        _non_sdr_validation_rejection_reason,
        _normalize_email,
    )

OWNER_ID = "005ABC"


def _make_task(task_type: str, status: str, owner_id: str = OWNER_ID) -> dict:
    return {
        "TaskTypeValue": task_type,
        "Status": status,
        "OwnerId": owner_id,
    }


def _created_days_ago(days: int) -> str:
    created = datetime.now(timezone.utc) - timedelta(days=days)
    return created.strftime("%Y-%m-%dT%H:%M:%S.000+0000")


class FindNonSdrOwnerCandidateTests(unittest.TestCase):

    def test_returns_candidate_when_both_tasks_present(self):
        tasks = [
            _make_task("Prospecting", "Completed"),
            _make_task("Meeting Scheduled", "Completed"),
        ]
        result = _find_non_sdr_owner_candidate(tasks, OWNER_ID)
        self.assertIsNotNone(result)
        self.assertIn("prospecting_task", result)
        self.assertIn("meeting_task", result)

    def test_meeting_not_started_is_valid(self):
        tasks = [
            _make_task("Prospecting", "Completed"),
            _make_task("Meeting Scheduled", "Not Started"),
        ]
        result = _find_non_sdr_owner_candidate(tasks, OWNER_ID)
        self.assertIsNotNone(result)

    def test_returns_none_when_prospecting_missing(self):
        tasks = [_make_task("Meeting Scheduled", "Completed")]
        self.assertIsNone(_find_non_sdr_owner_candidate(tasks, OWNER_ID))

    def test_returns_none_when_meeting_missing(self):
        tasks = [_make_task("Prospecting", "Completed")]
        self.assertIsNone(_find_non_sdr_owner_candidate(tasks, OWNER_ID))

    def test_returns_none_when_prospecting_not_complete(self):
        tasks = [
            _make_task("Prospecting", "Not Started"),
            _make_task("Meeting Scheduled", "Completed"),
        ]
        self.assertIsNone(_find_non_sdr_owner_candidate(tasks, OWNER_ID))

    def test_returns_none_when_tasks_belong_to_different_owner(self):
        tasks = [
            _make_task("Prospecting", "Completed", owner_id="005OTHER"),
            _make_task("Meeting Scheduled", "Completed", owner_id="005OTHER"),
        ]
        self.assertIsNone(_find_non_sdr_owner_candidate(tasks, OWNER_ID))

    def test_returns_none_when_empty_tasks(self):
        self.assertIsNone(_find_non_sdr_owner_candidate([], OWNER_ID))

    def test_task_type_case_insensitive(self):
        tasks = [
            _make_task("PROSPECTING", "completed"),
            _make_task("meeting scheduled", "COMPLETED"),
        ]
        result = _find_non_sdr_owner_candidate(tasks, OWNER_ID)
        self.assertIsNotNone(result)


class HasNotStartedProspectingAndMeetingTests(unittest.TestCase):

    def test_both_not_started(self):
        pros = [_make_task("Prospecting", "Not Started")]
        meet = [_make_task("Meeting Scheduled", "Not Started")]
        self.assertTrue(_has_not_started_prospecting_and_meeting(pros, meet))

    def test_prospecting_complete_meeting_not_started(self):
        pros = [_make_task("Prospecting", "Completed")]
        meet = [_make_task("Meeting Scheduled", "Not Started")]
        self.assertFalse(_has_not_started_prospecting_and_meeting(pros, meet))

    def test_empty_lists(self):
        self.assertFalse(_has_not_started_prospecting_and_meeting([], []))


class NonSdrRejectionReasonTests(unittest.TestCase):

    def test_no_tasks_at_all(self):
        reason = _non_sdr_validation_rejection_reason([], OWNER_ID, "Test User", "Partnership")
        self.assertIn("Prospecting", reason)
        self.assertIn("Meeting Scheduled", reason)

    def test_prospecting_exists_but_wrong_owner(self):
        tasks = [_make_task("Prospecting", "Completed", owner_id="005OTHER")]
        reason = _non_sdr_validation_rejection_reason(tasks, OWNER_ID, "Test User", "Partnership")
        self.assertIn("Prospecting", reason)
        self.assertIn("Test User", reason)

    def test_prospecting_not_complete(self):
        tasks = [
            _make_task("Prospecting", "In Progress"),
            _make_task("Meeting Scheduled", "Completed"),
        ]
        reason = _non_sdr_validation_rejection_reason(tasks, OWNER_ID, "Test User", "Partnership")
        self.assertIn("Complete", reason)

    def test_both_not_started_generates_combined_reason(self):
        tasks = [
            _make_task("Prospecting", "Not Started"),
            _make_task("Meeting Scheduled", "Not Started"),
        ]
        reason = _non_sdr_validation_rejection_reason(tasks, OWNER_ID, "Test User", "Partnership")
        self.assertIn("Not Started", reason)


class NormalizeEmailTests(unittest.TestCase):

    def test_plain_email(self):
        self.assertEqual(_normalize_email("user@example.com"), "user@example.com")

    def test_mailto_slack_format(self):
        self.assertEqual(
            _normalize_email("<mailto:User@Example.com>"),
            "user@example.com",
        )

    def test_mailto_prefix(self):
        self.assertEqual(
            _normalize_email("mailto:User@Example.com"),
            "user@example.com",
        )

    def test_pipe_format(self):
        self.assertEqual(
            _normalize_email("user@example.com|User Name"),
            "user@example.com",
        )

    def test_trailing_punctuation_stripped(self):
        self.assertEqual(_normalize_email("user@example.com."), "user@example.com")

    def test_none_returns_none(self):
        self.assertIsNone(_normalize_email(None))

    def test_empty_string_returns_none(self):
        self.assertIsNone(_normalize_email(""))

    def test_uppercase_lowercased(self):
        self.assertEqual(_normalize_email("USER@EXAMPLE.COM"), "user@example.com")


class FilterTasksWithinTypeWindowTests(unittest.TestCase):
    """activity_window_days_prospecting: Prospecting tiene 7 dias mas de ventana
    que el resto de tipos de tarea (Meeting Scheduled, First Contact Out/In)."""

    def test_non_prospecting_task_outside_base_window_is_dropped(self):
        tasks = [
            _make_task("Meeting Scheduled", "Completed")
            | {"CreatedDate": _created_days_ago(33)},
        ]
        with patch.object(reassignment.settings, "salesforce_activity_window_days", 30), \
             patch.object(reassignment.settings, "salesforce_activity_window_days_prospecting", 37):
            filtered = _filter_tasks_within_type_window(tasks)

        self.assertEqual(filtered, [])

    def test_prospecting_task_within_extended_window_is_kept(self):
        tasks = [
            _make_task("Prospecting", "Completed") | {"CreatedDate": _created_days_ago(33)},
        ]
        with patch.object(reassignment.settings, "salesforce_activity_window_days", 30), \
             patch.object(reassignment.settings, "salesforce_activity_window_days_prospecting", 37):
            filtered = _filter_tasks_within_type_window(tasks)

        self.assertEqual(filtered, tasks)

    def test_non_prospecting_task_within_base_window_is_kept(self):
        tasks = [
            _make_task("First Contact Out", "Completed") | {"CreatedDate": _created_days_ago(5)},
        ]
        with patch.object(reassignment.settings, "salesforce_activity_window_days", 30), \
             patch.object(reassignment.settings, "salesforce_activity_window_days_prospecting", 37):
            filtered = _filter_tasks_within_type_window(tasks)

        self.assertEqual(filtered, tasks)

    def test_task_without_parseable_date_is_kept(self):
        tasks = [_make_task("Meeting Scheduled", "Completed")]
        with patch.object(reassignment.settings, "salesforce_activity_window_days", 30), \
             patch.object(reassignment.settings, "salesforce_activity_window_days_prospecting", 37):
            filtered = _filter_tasks_within_type_window(tasks)

        self.assertEqual(filtered, tasks)

    def test_noop_when_prospecting_window_not_wider_than_base(self):
        tasks = [
            _make_task("Meeting Scheduled", "Completed")
            | {"CreatedDate": _created_days_ago(33)},
        ]
        with patch.object(reassignment.settings, "salesforce_activity_window_days", 30), \
             patch.object(reassignment.settings, "salesforce_activity_window_days_prospecting", 30):
            filtered = _filter_tasks_within_type_window(tasks)

        self.assertEqual(filtered, tasks)


if __name__ == "__main__":
    unittest.main()
