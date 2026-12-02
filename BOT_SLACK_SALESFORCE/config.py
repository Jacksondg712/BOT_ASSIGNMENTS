import json as _json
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

# Títulos permitidos para el FCO — editar BOT_SLACK_SALESFORCE/fco_titles.json
_fco_path = Path(__file__).with_name("fco_titles.json")
fco_allowed_assignee_titles: list = _json.loads(_fco_path.read_text(encoding="utf-8"))


class Settings(BaseSettings):
    # ------------------------------------------------------------------ #
    #  SECRETOS — deben estar en variables de entorno (.env raiz / sistema)     #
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
    salesforce_base_url: str = _cfg.get("base_url", "https://your-instance.my.salesforce.com")
    salesforce_login_url: str = _cfg.get("login_url", "https://login.salesforce.com")
    salesforce_api_version: str = _cfg.get("api_version", "v61.0")

    salesforce_activity_window_days: int = int(_cfg.get("activity_window_days", 30))
    # Prospecting tiene 7 dias mas de ventana que el resto de tipos de tarea (Meeting
    # Scheduled, First Contact Out/In). Si no esta configurado, cae al valor general.
    salesforce_activity_window_days_prospecting: int = int(
        _cfg.get("activity_window_days_prospecting", _cfg.get("activity_window_days", 30))
    )

    sales_test_owner_email: str = _cfg.get("test_owner_email", "")
    sales_test_owner_name: str = _cfg.get("test_owner_name", "")

    class Config:
        # Orden de carga: .env raiz (servidor) y luego .env de la carpeta del bot
        # (compatibilidad con el setup anterior; si existe, tiene prioridad).
        # Las variables de entorno reales del sistema siempre ganan.
        env_file = (
            Path(__file__).parent.parent / ".env",
            Path(__file__).with_name(".env"),
        )
        extra = "ignore"


settings = Settings()
