import json
import logging
import re
import unicodedata
from typing import Any, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from slack_sdk.signature import SignatureVerifier

from BOT_SLACK_APOLLO.config import settings as apollo_settings
from BOT_SLACK_APOLLO.services.reassignment import (
    build_apollo_reassignment_config,
    handle_request as handle_apollo_request,
)
from BOT_SLACK_SALESFORCE.config import settings as salesforce_settings
from BOT_SLACK_SALESFORCE.services.reassignment import (
    handle_request as handle_salesforce_request,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Open English Slack Reassignment Router",
    description="Enruta solicitudes de Slack hacia Salesforce o Apollo segun el tipo de solicitud.",
    version="1.0.0",
)

_REQUEST_SALESFORCE = "salesforce"
_REQUEST_APOLLO = "apollo"
_REQUESTER_LINE_RE = re.compile(
    r"solicitud\s+enviada\s+por[^\n<]*<@([A-Z0-9]+)>",
    re.IGNORECASE,
)
_SLACK_USER_MENTION_RE = re.compile(r"<@([A-Z0-9]+)>")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "routes": {
            "Reasignacion Lead/Account": "BOT_SLACK_SALESFORCE",
            "Reasignacion de contacto Apollo": "BOT_SLACK_APOLLO",
        },
    }


@app.post("/events", include_in_schema=False)
@app.post("/slack/events")
async def slack_events(request: Request, background_tasks: BackgroundTasks):
    body_bytes = await request.body()
    body_str = body_bytes.decode("utf-8")

    body = json.loads(body_str)

    # El challenge de Slack se responde ANTES de validar la firma para que
    # la URL pueda registrarse aunque las env vars aún no estén configuradas.
    if body.get("type") == "url_verification":
        return PlainTextResponse(body["challenge"])

    if not _get_verifier().is_valid_request(body_str, dict(request.headers)):
        logger.warning("Solicitud con firma invalida rechazada.")
        raise HTTPException(status_code=403, detail="Invalid Slack signature")

    event = body.get("event", {})
    event_type = event.get("type")
    event_subtype = event.get("subtype")
    event_channel = event.get("channel")
    event_ts = event.get("ts")
    event_thread_ts = event.get("thread_ts")

    # Para message_changed (mensaje editado), Slack anida el contenido nuevo en event.message.
    # Extraemos ese objeto para poder leer text/blocks correctamente.
    inner = event.get("message", event) if event_subtype == "message_changed" else event
    event_user = inner.get("user") or event.get("user")
    text = _event_text(inner)
    requester_slack_id = _extract_requester_slack_id(text) or event_user
    route = _detect_request_route(text)

    logger.info(
        "Slack event recibido: type=%s subtype=%s channel=%s user=%s route=%s text=%r",
        event_type,
        event_subtype,
        event_channel,
        event_user,
        route,
        text[:600],
    )

    # Mensajes que nunca queremos procesar aunque tengan keywords
    _SKIP_SUBTYPES = {"message_deleted"}
    if event_subtype in _SKIP_SUBTYPES:
        return {"ok": True}

    is_thread_reply = bool(event_thread_ts) and event_thread_ts != event_ts

    # Si se detectó ruta (el texto contiene la keyword), aceptamos cualquier subtype
    # de mensaje para soportar Slack Workflows que usan subtypes no estándar.
    # Sin ruta detectada, solo aceptamos subtypes conocidos para evitar loops.
    _STANDARD_SUBTYPES = {None, "bot_message"}
    if route:
        is_supported_message = event_type == "message"
    else:
        is_supported_message = event_type == "message" and event_subtype in _STANDARD_SUBTYPES

    if not is_supported_message or is_thread_reply:
        logger.info(
            "Evento ignorado: type=%s subtype=%s route=%s is_supported=%s is_thread_reply=%s",
            event_type,
            event_subtype,
            route,
            is_supported_message,
            is_thread_reply,
        )
        return {"ok": True}

    if not route:
        return {"ok": True, "route": "UNSUPPORTED"}

    if route == _REQUEST_SALESFORCE:
        background_tasks.add_task(
            handle_salesforce_request,
            text=text,
            requester_slack_id=requester_slack_id,
            channel_id=event_channel,
            message_ts=event_ts,
        )
        return {"ok": True, "route": "BOT_SLACK_SALESFORCE"}

    if route == _REQUEST_APOLLO:
        request_config = build_apollo_reassignment_config(text)
        background_tasks.add_task(
            handle_apollo_request,
            text=text,
            requester_slack_id=requester_slack_id,
            channel_id=event_channel,
            message_ts=event_ts,
            owner_name_override=request_config["owner_name_override"],
            owner_email_override=request_config.get("owner_email_override"),
            owner_override_required=request_config.get("owner_override_required", False),
            allowed_record_types=request_config["allowed_record_types"],
            mode=request_config["mode"],
        )
        return {"ok": True, "route": "BOT_SLACK_APOLLO"}

    return {"ok": True}


def _get_slack_signing_secret() -> str:
    salesforce_secret = salesforce_settings.slack_signing_secret.strip()
    apollo_secret = apollo_settings.slack_signing_secret.strip()
    secrets = [secret for secret in (salesforce_secret, apollo_secret) if secret]

    if not secrets:
        raise RuntimeError(
            "Configura SLACK_SIGNING_SECRET como variable de entorno (SLACK_SIGNING_SECRET)."
        )

    if len(set(secrets)) > 1:
        logger.warning(
            "Los SLACK_SIGNING_SECRET de Salesforce y Apollo son diferentes. "
            "Se usara el de BOT_SLACK_SALESFORCE para validar el endpoint raiz."
        )

    return salesforce_secret or apollo_secret


_verifier_instance: Optional[SignatureVerifier] = None


def _get_verifier() -> SignatureVerifier:
    global _verifier_instance
    if _verifier_instance is None:
        _verifier_instance = SignatureVerifier(_get_slack_signing_secret())
    return _verifier_instance


def _detect_request_route(text: str) -> Optional[str]:
    normalized = _normalized_for_match(text)
    is_salesforce = "reasignacion lead account" in normalized
    is_apollo = "reasignacion de contacto apollo" in normalized

    if is_salesforce and is_apollo:
        logger.warning("Solicitud ambigua: contiene marcadores Salesforce y Apollo.")
        return None
    if is_salesforce:
        return _REQUEST_SALESFORCE
    if is_apollo:
        return _REQUEST_APOLLO
    return None


def _extract_requester_slack_id(text: str) -> Optional[str]:
    match = _REQUESTER_LINE_RE.search(text or "")
    if match:
        return match.group(1)

    match = _SLACK_USER_MENTION_RE.search(text or "")
    if match:
        return match.group(1)
    return None


def _event_text(event: dict[str, Any]) -> str:
    parts = []
    if event.get("text"):
        parts.append(str(event["text"]))

    for text_part in _iter_slack_text(event.get("blocks", [])):
        if text_part and text_part not in parts:
            parts.append(text_part)

    return "\n".join(parts)


def _iter_slack_text(value: Any):
    if isinstance(value, dict):
        user_id = value.get("user_id")
        if isinstance(user_id, str):
            yield f"<@{user_id}>"

        for key in ("text", "url"):
            text = value.get(key)
            if isinstance(text, str):
                yield text
        for child in value.values():
            yield from _iter_slack_text(child)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_slack_text(item)


def _normalized_for_match(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    without_accents = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", without_accents.lower()).strip()


