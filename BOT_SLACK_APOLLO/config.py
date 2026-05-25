from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Slack
    slack_bot_token: str
    slack_signing_secret: str
    slack_apollo_request_channel_id: str = "C04A26Q6G2C"
    slack_test_channel_id: str = ""
    slack_manual_review_channel_id: str = "C0B4PUF4GTV"

    # Apollo
    apollo_api_key: str
    apollo_base_url: str = "https://api.apollo.io/api/v1"
    apollo_account_email: str = ""
    apollo_test_owner_name: str = ""
    apollo_test_owner_email: str = ""

    # Business rules
    inactivity_threshold_days: int = 30

    class Config:
        env_file = Path(__file__).with_name(".env")
        extra = "ignore"


settings = Settings()
