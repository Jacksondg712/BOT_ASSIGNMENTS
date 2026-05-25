import unittest

try:
    from BOT_SLACK_APOLLO.utils.url_parser import extract_apollo_records, parse_apollo_url
except ImportError:
    from utils.url_parser import extract_apollo_records, parse_apollo_url


class ApolloUrlParserTests(unittest.TestCase):
    def test_parse_common_apollo_routes(self):
        cases = {
            "https://app.apollo.io/#/contacts/contact_1": ("contact", "contact_1"),
            "https://app.apollo.io/#/people/person-1?tab=activity": ("contact", "person-1"),
            "https://app.apollo.io/#/accounts/account_1/details": ("account", "account_1"),
            "https://app.apollo.io/#/organizations/org-1": ("account", "org-1"),
            "https://app.apollo.io/#/companies/company_1": ("account", "company_1"),
        }

        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(parse_apollo_url(url), expected)

    def test_extracts_mixed_slack_links_and_preserves_order(self):
        text = "\n".join(
            [
                "<https://app.apollo.io/#/people/person-1?tab=activity|Mauricio Leon>",
                "<https://app.apollo.io/#/accounts/account-1|Cuenta 1>",
                "https://app.apollo.io/#/contacts/contact-1,",
                "https://app.apollo.io/#/contacts/contact-1",
            ]
        )

        self.assertEqual(
            extract_apollo_records(text),
            [
                ("contact", "person-1"),
                ("account", "account-1"),
                ("contact", "contact-1"),
            ],
        )

    def test_extracts_up_to_40_mixed_links(self):
        links = []
        expected = []

        for index in range(20):
            contact_id = f"person-{index}"
            account_id = f"account-{index}"
            links.append(f"<https://app.apollo.io/#/people/{contact_id}|Person {index}>")
            links.append(f"<https://app.apollo.io/#/accounts/{account_id}|Account {index}>")
            expected.append(("contact", contact_id))
            expected.append(("account", account_id))

        self.assertEqual(extract_apollo_records("\n".join(links)), expected)


if __name__ == "__main__":
    unittest.main()
