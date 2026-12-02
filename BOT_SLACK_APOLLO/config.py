import os as _os
import sys as _sys
from pathlib import Path

from pydantic_settings import BaseSettings

# Carga la sección "apollo" del app_config.json raíz
try:
    from shared.app_config import load_section as _load
except ImportError:
    _root = str(Path(__file__).parent.parent)
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    from shared.app_config import load_section as _load

_cfg = _load("apollo")


class Settings(BaseSettings):
    # ------------------------------------------------------------------ #
    #  SECRETOS — deben estar en variables de entorno (.env raiz / sistema)     #
    #  Default "" permite que el módulo importe aunque falten vars        #
    #  (necesario para que Slack pueda verificar la URL del endpoint).    #
    # ------------------------------------------------------------------ #
    slack_bot_token: str = ""
    slack_signing_secret: str = ""
    apollo_api_key: str = ""

    # ------------------------------------------------------------------ #
    #  CONFIGURACIÓN — valores desde app_config.json (sin env necesario)  #
    # ------------------------------------------------------------------ #
    slack_apollo_request_channel_id: str = _cfg.get("request_channel_id", "C04A26Q6G2C")
    slack_test_channel_id: str = _cfg.get("test_channel_id", "")

    apollo_base_url: str = _cfg.get("base_url", "https://api.apollo.io/api/v1")
    apollo_account_email: str = _cfg.get("account_email", "")

    inactivity_threshold_days: int = int(_cfg.get("inactivity_threshold_days", 30))

    apollo_test_owner_name: str = _cfg.get("test_owner_name", "")
    apollo_test_owner_email: str = _cfg.get("test_owner_email", "")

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
