import sys as _sys
from pathlib import Path

from pydantic_settings import BaseSettings

# Carga la sección "salesforce" del app_config.json raíz
try:
    from shared.app_config import load_section as _load
except ImportError:
    _root = str(Path(__file__).parent.parent)
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    from shared.app_config import load_section as _load

_cfg = _load("salesforce")

# fco_allowed_assignee_titles puede ser lista (JSON) o string (env var heredado)
_fco_titles = _cfg.get(
    "fco_allowed_assignee_titles",
    ["Business Development Executive", "Partnership Sales Executive", "Jr. Business Development Manager"],
)
if isinstance(_fco_titles, list):
    _fco_titles = ",".join(_fco_titles)


class Settings(BaseSettings):
    # ------------------------------------------------------------------ #
    #  SECRETOS — deben estar en variables de entorno (Vercel / .env)     #
    # ------------------------------------------------------------------ #
    slack_bot_token: str = ""
    slack_signing_secret: str = ""

    # Salesforce: usar OAuth (client_id + client_secret) O SOAP (username + password + token)
    salesforce_client_id: str = ""
    salesforce_client_secret: str = ""
    salesforce_username: str = ""
    salesforce_password: str = ""
    salesforce_security_token: str = ""

    # ------------------------------------------------------------------ #
    #  CONFIGURACIÓN — valores desde app_config.json (sin env necesario)  #
    # ------------------------------------------------------------------ #
    slack_salesforce_request_channel_id: str = _cfg.get("request_channel_id", "")
    slack_test_channel_id: str = _cfg.get("test_channel_id", "")

    salesforce_base_url: str = _cfg.get("base_url", "https://your-instance.my.salesforce.com")
    salesforce_login_url: str = _cfg.get("login_url", "https://login.salesforce.com")
    salesforce_api_version: str = _cfg.get("api_version", "v61.0")

    salesforce_activity_window_days: int = int(_cfg.get("activity_window_days", 30))
    salesforce_fco_allowed_assignee_titles: str = _fco_titles

    sales_test_owner_email: str = _cfg.get("test_owner_email", "")
    sales_test_owner_name: str = _cfg.get("test_owner_name", "")

    class Config:
        env_file = Path(__file__).with_name(".env")
        extra = "ignore"


settings = Settings()
