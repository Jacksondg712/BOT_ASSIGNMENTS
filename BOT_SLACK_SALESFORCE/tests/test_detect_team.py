import unittest

try:
    from BOT_SLACK_SALESFORCE.services.reassignment import detect_team
except ImportError:
    from services.reassignment import detect_team


class DetectTeamTests(unittest.TestCase):

    # --- aliases directos ---

    def test_sdr_exact(self):
        self.assertEqual(detect_team("Area: SDR"), "SDR")

    def test_sdr_lowercase(self):
        self.assertEqual(detect_team("area: sdr"), "SDR")

    def test_sdr_in_body_text(self):
        self.assertEqual(detect_team("Solicitud del equipo SDR para reasignacion"), "SDR")

    def test_partnership(self):
        self.assertEqual(detect_team("B2B Area: Partnership"), "Partnership")

    def test_business_development_correct_spelling(self):
        self.assertEqual(detect_team("Area: Business Development"), "Business Development")

    def test_business_development_typo(self):
        # "bussines development" es el typo registrado en _SUPPORTED_TEAMS
        self.assertEqual(detect_team("Area: Bussines Development"), "Business Development")

    def test_customer_success(self):
        self.assertEqual(detect_team("Area: Customer Success"), "Customer Success")

    def test_emkt_dash(self):
        self.assertEqual(detect_team("Area: E-mkt"), "E-mkt")

    def test_emkt_no_dash(self):
        self.assertEqual(detect_team("Area: Emkt"), "E-mkt")

    def test_emkt_space(self):
        self.assertEqual(detect_team("Area: E Mkt"), "E-mkt")

    # --- campo "Area:" tiene prioridad sobre mención libre ---

    def test_field_takes_priority_over_body(self):
        text = "Area: SDR\nTenemos reunion con el equipo Customer Success"
        self.assertEqual(detect_team(text), "SDR")

    # --- casos sin equipo reconocido ---

    def test_unknown_team_returns_none(self):
        self.assertIsNone(detect_team("Area: Marketing"))

    def test_empty_string_returns_none(self):
        self.assertIsNone(detect_team(""))

    def test_no_team_mention_returns_none(self):
        self.assertIsNone(detect_team("Reasignacion de cuenta en Salesforce"))

    # --- normalización de acentos ---

    def test_area_label_with_accent_ignored(self):
        # "área" con tilde debe funcionar igual que "area"
        self.assertEqual(detect_team("Área: SDR"), "SDR")

    # --- labels alternativos del campo ---

    def test_b2b_area_label(self):
        self.assertEqual(detect_team("B2B Area: Partnership"), "Partnership")

    def test_department_label(self):
        self.assertEqual(
            detect_team("A que departamento perteneces: Business Development"),
            "Business Development",
        )


if __name__ == "__main__":
    unittest.main()
