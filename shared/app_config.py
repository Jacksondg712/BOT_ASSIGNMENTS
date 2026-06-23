"""
Loader del archivo app_config.json que contiene toda la configuración
no-sensible de los bots (channel IDs, URLs, thresholds, etc.).

Los secretos (tokens, API keys) siguen leyéndose desde variables de entorno.
"""

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).parent.parent
_JSON_PATH = _ROOT / "app_config.json"


def load_section(section: str) -> dict[str, Any]:
    """Devuelve la sección indicada del app_config.json, o {} si no existe."""
    try:
        raw = _JSON_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data.get(section, {})
    except FileNotFoundError:
        logger.debug("app_config.json no encontrado en %s", _JSON_PATH)
        return {}
    except json.JSONDecodeError as exc:
        logger.warning("app_config.json tiene formato inválido: %s", exc)
        return {}
    except Exception as exc:
        logger.warning("No se pudo leer app_config.json: %s", exc)
        return {}
