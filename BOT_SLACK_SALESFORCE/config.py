from pathlib import Path

from pydantic_settings import BaseSettings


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
        env_file = Path(__file__).with_name(".env")
        extra = "ignore"


settings = Settings()
