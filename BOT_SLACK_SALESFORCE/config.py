import json
from pathlib import Path

from pydantic_settings import BaseSettings

ROOT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
ROOT_SETTINGS_FILE = Path(__file__).resolve().parents[1] / "settings.json"


def _load_json_settings() -> dict[str, object]:
    if not ROOT_SETTINGS_FILE.exists():
        return {}

    with ROOT_SETTINGS_FILE.open(encoding="utf-8") as file:
        payload = json.load(file)

    if not isinstance(payload, dict):
        raise ValueError(f"{ROOT_SETTINGS_FILE} debe contener un objeto JSON.")

    return {
        key.lower(): value
        for key, value in payload.items()
        if value not in ("", None)
    }


class Settings(BaseSettings):
    # Slack
    slack_bot_token: str = ""
    slack_signing_secret: str = ""
    slack_salesforce_request_channel_id: str = ""
    slack_test_channel_id: str = ""
    slack_manual_review_channel_id: str = "C0B4PUF4GTV"

    # Salesforce
    salesforce_base_url: str = "https://your-instance.my.salesforce.com"
    salesforce_login_url: str = "https://login.salesforce.com"
    salesforce_api_version: str = "v61.0"
    salesforce_client_id: str = ""
    salesforce_client_secret: str = ""
    salesforce_username: str = ""
    salesforce_password: str = ""
    salesforce_security_token: str = ""
    salesforce_activity_window_days: int = 30
    salesforce_fco_allowed_assignee_titles: str = (
        "Business Development Executive,"
        "Partnership Sales Executive,"
        "Jr. Business Development Manager"
    )
    sales_test_owner_email: str = ""
    sales_test_owner_name: str = ""

    class Config:
        env_file = ROOT_ENV_FILE
        env_ignore_empty = True
        extra = "ignore"


settings = Settings(**_load_json_settings())
