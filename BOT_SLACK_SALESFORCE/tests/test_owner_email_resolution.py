import asyncio
import unittest
from unittest.mock import patch

try:
    from BOT_SLACK_SALESFORCE.services import reassignment
except ImportError:
    from services import reassignment


class SalesforceOwnerEmailResolutionTests(unittest.TestCase):
    def test_sdr_owner_is_resolved_by_slack_email_only(self):
        class FakeSalesforce:
            def __init__(self):
                self.calls = []

            async def find_active_user(self, email=None, name=None):
                self.calls.append({"email": email, "name": name})
                if email == "ezequiel.hinojal@openenglish.com":
                    return {
                        "Id": "005EZE",
                        "Name": "Ezequiel Hinojal",
                        "Email": email,
                        "IsActive": True,
                    }
                return None

        fake_salesforce = FakeSalesforce()

        with patch(f"{reassignment.__name__}.salesforce", fake_salesforce):
            owner = asyncio.run(
                reassignment._resolve_sdr_assignment_owner(
                    requested_owner_name="Eze Hinojal",
                    requested_owner_email="ezequiel.hinojal@openenglish.com",
                )
            )

        self.assertEqual(owner["Id"], "005EZE")
        self.assertEqual(
            fake_salesforce.calls,
            [{"email": "ezequiel.hinojal@openenglish.com", "name": None}],
        )

    def test_email_is_normalized(self):
        self.assertEqual(
            reassignment._normalize_email("<mailto:Ezequiel.Hinojal@OpenEnglish.com>"),
            "ezequiel.hinojal@openenglish.com",
        )


if __name__ == "__main__":
    unittest.main()
