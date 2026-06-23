import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("SLACK_BOT_TOKEN", "xoxb-test")
os.environ.setdefault("SLACK_SIGNING_SECRET", "test-secret")
os.environ.setdefault("SLACK_APOLLO_REQUEST_CHANNEL_ID", "C_REQUEST")
os.environ.setdefault("SLACK_TEST_CHANNEL_ID", "C_TEST")
os.environ.setdefault("APOLLO_API_KEY", "apollo-test")

from BOT_SLACK_APOLLO.config import settings
from BOT_SLACK_APOLLO.services.apollo_client import ApolloClient


class ApolloActivityValidationTests(unittest.TestCase):
    def setUp(self):
        self.client = ApolloClient()
        self.owner_id = "owner-pamela"
        self.owner_name = "Pamela Verastegui"
        self.owner_email = "pamela.verastegui@example.com"

    def _date(self, *, days: int) -> str:
        return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()

    def test_ignores_recent_activity_when_owner_is_only_record_context(self):
        activities = [
            {
                "date": self._date(days=-1),
                "owner": {
                    "id": self.owner_id,
                    "name": self.owner_name,
                    "email": self.owner_email,
                },
                "user": {
                    "id": self.owner_id,
                    "name": self.owner_name,
                    "email": self.owner_email,
                },
                "sender": {"name": "Ana Cristina Vallejo", "email": "ana.vallejo@example.com"},
            }
        ]

        self.assertFalse(
            self.client.owner_has_activity(
                activities,
                self.owner_id,
                self.owner_name,
                self.owner_email,
            )
        )

    def test_counts_recent_activity_from_current_owner(self):
        activities = [
            {
                "date": self._date(days=-1),
                "sender": {
                    "id": self.owner_id,
                    "name": self.owner_name,
                    "email": self.owner_email,
                },
            }
        ]

        self.assertTrue(
            self.client.owner_has_activity(
                activities,
                self.owner_id,
                self.owner_name,
                self.owner_email,
            )
        )

    def test_uses_activity_date_before_recent_updated_at(self):
        activities = [
            {
                "date": self._date(days=-(settings.inactivity_threshold_days + 1)),
                "updated_at": self._date(days=-1),
                "sender": {
                    "id": self.owner_id,
                    "name": self.owner_name,
                    "email": self.owner_email,
                },
            }
        ]

        self.assertFalse(
            self.client.owner_has_activity(
                activities,
                self.owner_id,
                self.owner_name,
                self.owner_email,
            )
        )

    def test_future_activity_does_not_count_as_recent_activity(self):
        activities = [
            {
                "due_at": self._date(days=1),
                "sender": {
                    "id": self.owner_id,
                    "name": self.owner_name,
                    "email": self.owner_email,
                },
            }
        ]

        self.assertFalse(
            self.client.owner_has_activity(
                activities,
                self.owner_id,
                self.owner_name,
                self.owner_email,
            )
        )


if __name__ == "__main__":
    unittest.main()
