import os
import unittest
from unittest.mock import AsyncMock, patch

os.environ["SLACK_BOT_TOKEN"] = "xoxb-test"
os.environ["SLACK_SIGNING_SECRET"] = "test-secret"
os.environ["SLACK_APOLLO_REQUEST_CHANNEL_ID"] = "C_REQUEST"
os.environ["SLACK_TEST_CHANNEL_ID"] = "C_TEST"
os.environ["APOLLO_API_KEY"] = "apollo-test"
os.environ["APOLLO_TEST_OWNER_NAME"] = "Default Owner"
os.environ["APOLLO_TEST_OWNER_EMAIL"] = "default.owner@example.com"

try:
    from BOT_SLACK_APOLLO.services import reassignment
except ImportError:
    from services import reassignment

extract_owner_email_override = reassignment.extract_owner_email_override
extract_owner_name_override = reassignment.extract_owner_name_override
get_request_config = reassignment.get_request_config
handle_request = reassignment.handle_request


class OwnerOverrideTests(unittest.TestCase):
    def test_request_config_ignores_text_owner_and_uses_requester_email_flow(self):
        text = """
Tipo de Solicitud: Reasignacion de contacto Apollo
Observaciones Generales:
OWNER_NAME: Jessica Pedroso
OWNER_EMAIL: fallback@example.com
https://app.apollo.io/#/contacts/contact-1
"""

        config = get_request_config("C_REQUEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertIsNone(config["owner_email_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")
        self.assertEqual(extract_owner_name_override(text), "Jessica Pedroso")
        self.assertEqual(extract_owner_email_override(text), "fallback@example.com")

    def test_extracts_owner_name_without_colon(self):
        text = "Observaciones Generales\nOWNER_NAME Jessica Pedroso"

        self.assertEqual(extract_owner_name_override(text), "Jessica Pedroso")

    def test_extracts_owner_name_from_observaciones_field(self):
        text = """
Urgencia: High
Tipo de Solicitud: Reasignaci\u00f3n de contacto Apollo
Link Salesforce: https://app.apollo.io/#/contacts/contact-1
Observaciones: Mariana Lima
"""

        config = get_request_config("C_REQUEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")
        self.assertEqual(extract_owner_name_override(text), "Mariana Lima")

    def test_extracts_owner_name_from_slack_observaciones_line_with_emoji_code(self):
        text = """
Solicitud enviada por: <@U123>
• :rotating_light: Urgencia: High
• :question: Tipo de Solicitud: Reasignaci\u00f3n de contacto Apollo
• :link: Link Salesforce: https://app.apollo.io/#/contacts/contact-1
• :speech_balloon: Observaciones: Mariana Lima
"""

        config = get_request_config("C_REQUEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")
        self.assertEqual(extract_owner_name_override(text), "Mariana Lima")

    def test_request_channel_requires_owner_from_request_text(self):
        text = """
Solicitud enviada por: <@U123>
Tipo de Solicitud: Reasignaci\u00f3n de contacto Apollo
Observaciones: sin owner
https://app.apollo.io/#/contacts/contact-1
"""

        config = get_request_config("C_REQUEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertIsNone(config["owner_email_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")

    def test_ignores_empty_observaciones_owner_values(self):
        text = "Observaciones: sin owner\nhttps://app.apollo.io/#/contacts/contact-1"

        self.assertIsNone(extract_owner_name_override(text))

    def test_extracts_owner_email_from_observations(self):
        text = """
Tipo de Solicitud: Reasignacion de contacto Apollo
Observaciones Generales:
OWNER_EMAIL: owner@example.com
https://app.apollo.io/#/contacts/contact-1
"""

        config = get_request_config("C_REQUEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertIsNone(config["owner_email_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")
        self.assertEqual(extract_owner_email_override(text), "owner@example.com")

    def test_extracts_owner_email_from_slack_mailto(self):
        text = "Observaciones Generales\nOWNER_EMAIL = <mailto:jane.doe@example.com|jane.doe@example.com>"

        self.assertEqual(extract_owner_email_override(text), "jane.doe@example.com")

    def test_test_channel_uses_requester_email_flow(self):
        text = "Observaciones Generales: sin owner\nhttps://app.apollo.io/#/contacts/contact-1"

        config = get_request_config("C_TEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertIsNone(config["owner_email_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")

    def test_test_channel_allows_missing_fixed_owner_settings(self):
        text = "Observaciones Generales: sin owner\nhttps://app.apollo.io/#/contacts/contact-1"

        with patch(f"{reassignment.__name__}.settings.apollo_test_owner_name", ""), patch(
            f"{reassignment.__name__}.settings.apollo_test_owner_email", ""
        ):
            config = get_request_config("C_TEST", text)

        self.assertIsNotNone(config)
        self.assertIsNone(config["owner_name_override"])
        self.assertIsNone(config["owner_email_override"])
        self.assertFalse(config["owner_override_required"])
        self.assertEqual(config["mode"], "records_by_requester_email")

    def test_handle_request_resolves_owner_by_slack_email(self):
        class FakeApollo:
            def __init__(self):
                self.calls = []

            async def get_user_by_name(self, name):
                self.calls.append(("name", name))
                return {"id": "new-owner", "name": name, "email": "name.owner@example.com"}

            async def get_user_by_email(self, email):
                self.calls.append(("email", email))
                return {"id": "email-owner", "name": "Ezequiel Hinojal", "email": email}

            async def get_record(self, record_type, record_id):
                return {
                    "id": record_id,
                    "name": "Test Contact",
                    "owner_id": "old-owner",
                    "owner": {"name": "Old Owner", "email": "old@example.com"},
                }

            async def get_activities(self, record_type, record_id):
                raise AssertionError("No se debe bloquear por /activities para reasignar owner.")

            async def update_owner(self, record_type, record_id, new_owner_id):
                self.updated_owner_id = new_owner_id
                return True

            def extract_owner_info(self, record):
                return record["owner_id"], record["owner"]["name"], record["owner"]["email"]

            def is_do_not_contact(self, record):
                return False

            def has_active_opportunity_really_status(self, record):
                return False

            def has_recent_ownership_assignment(self, record):
                return False

            def owner_has_activity(self, activities, owner_id, owner_name, owner_email):
                raise AssertionError("No se debe bloquear por actividad ambigua de Apollo.")

            def is_inactive(self, last_activity_date):
                return True

        fake_apollo = FakeApollo()
        fake_slack = type(
            "FakeSlack",
            (),
            {
                "get_reaction_names": AsyncMock(return_value=set()),
                "add_reaction": AsyncMock(),
                "post_message": AsyncMock(),
                "get_user_email": AsyncMock(return_value="ezequiel.hinojal@openenglish.com"),
            },
        )()

        text = (
            "Solicitud enviada por: <@U123>\n"
            "OWNER_NAME: Jessica Pedroso\n"
            "OWNER_EMAIL: fallback@example.com\n"
            "https://app.apollo.io/#/contacts/contact-1"
        )

        with patch(f"{reassignment.__name__}.apollo", fake_apollo), patch(
            f"{reassignment.__name__}.slack_svc",
            fake_slack,
        ):
            import asyncio

            asyncio.run(
                handle_request(
                    text=text,
                    requester_slack_id="U123",
                    channel_id="C_REQUEST",
                    message_ts="123.456",
                    owner_name_override=None,
                    owner_email_override=None,
                    owner_override_required=False,
                    allowed_record_types=("contact", "account"),
                    mode="records_by_requester_email",
                )
            )

        self.assertEqual(fake_apollo.calls, [("email", "ezequiel.hinojal@openenglish.com")])
        self.assertEqual(fake_apollo.updated_owner_id, "email-owner")


if __name__ == "__main__":
    unittest.main()
