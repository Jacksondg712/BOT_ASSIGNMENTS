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
    slack_apollo_request_channel_id: str = "C04A26Q6G2C"
    slack_test_channel_id: str = ""
    slack_manual_review_channel_id: str = "C0B4PUF4GTV"

    # Apollo
    apollo_api_key: str = ""
    apollo_base_url: str = "https://api.apollo.io/api/v1"
    apollo_account_email: str = ""
    apollo_test_owner_name: str = ""
    apollo_test_owner_email: str = ""

    # Business rules
    inactivity_threshold_days: int = 30

    class Config:
        env_file = ROOT_ENV_FILE
        env_ignore_empty = True
        extra = "ignore"


settings = Settings(**_load_json_settings())
