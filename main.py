import json
import logging
import re
import unicodedata
from typing import Any, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from slack_sdk.errors import SlackApiError
from slack_sdk.signature import SignatureVerifier
from slack_sdk.web.async_client import AsyncWebClient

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
_MAX_FORWARD_TEXT_LENGTH = 2800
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


@app.post("/events")
@app.post("/slack/events")
async def slack_events(request: Request, background_tasks: BackgroundTasks):
    body_bytes = await request.body()
    body_str = body_bytes.decode("utf-8")

    if not _verifier.is_valid_request(body_str, dict(request.headers)):
        logger.warning("Solicitud con firma invalida rechazada.")
        raise HTTPException(status_code=403, detail="Invalid Slack signature")

    body = json.loads(body_str)

    if body.get("type") == "url_verification":
        return PlainTextResponse(body["challenge"])

    event = body.get("event", {})
    event_type = event.get("type")
    text = _event_text(event)
    event_channel = event.get("channel")
    event_user = event.get("user")
    event_ts = event.get("ts")
    event_thread_ts = event.get("thread_ts")
    event_subtype = event.get("subtype")
    requester_slack_id = _extract_requester_slack_id(text) or event_user
    route = _detect_request_route(text)

    logger.info(
        "Slack event recibido: type=%s channel=%s user=%s subtype=%s route=%s text=%r",
        event_type,
        event_channel,
        event_user,
        event_subtype,
        route,
        text[:300],
    )

    is_supported_message = event_type == "message" and event_subtype in (None, "bot_message")
    is_thread_reply = bool(event_thread_ts) and event_thread_ts != event_ts

    if not is_supported_message or is_thread_reply:
        logger.info(
            "Evento ignorado: is_supported_message=%s is_thread_reply=%s route=%s subtype=%s",
            is_supported_message,
            is_thread_reply,
            route,
            event_subtype,
        )
        return {"ok": True}

    if not route:
        request_type = _extract_request_type_label(text) or "No detectado"
        background_tasks.add_task(
            _handle_unsupported_request,
            source="Slack Router",
            reason=f"Tipo de solicitud no soportado: {request_type}",
            original_text=text,
            original_channel=event_channel,
            message_ts=event_ts,
            requester_slack_id=requester_slack_id,
        )
        return {"ok": True, "route": "MANUAL_REVIEW"}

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
            "Configura SLACK_SIGNING_SECRET en BOT_SLACK_SALESFORCE/.env o BOT_SLACK_APOLLO/.env."
        )

    if len(set(secrets)) > 1:
        logger.warning(
            "Los SLACK_SIGNING_SECRET de Salesforce y Apollo son diferentes. "
            "Se usara el de BOT_SLACK_SALESFORCE para validar el endpoint raiz."
        )

    return salesforce_secret or apollo_secret


def _get_slack_bot_token() -> str:
    return salesforce_settings.slack_bot_token.strip() or apollo_settings.slack_bot_token.strip()


def _get_manual_review_channel_id() -> str:
    return (
        salesforce_settings.slack_manual_review_channel_id.strip()
        or apollo_settings.slack_manual_review_channel_id.strip()
        or "C0B4PUF4GTV"
    )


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


def _extract_request_type_label(text: str) -> Optional[str]:
    for line in (text or "").splitlines():
        match = re.search(r"tipo\s+de\s+solicitud\s*:\s*(?P<value>.+)", line, re.IGNORECASE)
        if match:
            return match.group("value").strip() or None
    return None


async def _forward_to_manual_review(
    *,
    source: str,
    reason: str,
    original_text: str,
    original_channel: Optional[str],
    message_ts: Optional[str],
    requester_slack_id: Optional[str] = None,
    details: Optional[str] = None,
) -> bool:
    manual_channel = _get_manual_review_channel_id()
    bot_token = _get_slack_bot_token()
    if not manual_channel or not bot_token:
        logger.warning("No se pudo reenviar a revision manual: falta canal o token Slack.")
        return False

    requester = f"<@{requester_slack_id}>" if requester_slack_id else "No identificado"
    original_ref = (
        f"<#{original_channel}> / `{message_ts}`"
        if original_channel and message_ts
        else "No disponible"
    )
    text = "\n".join(
        [
            ":warning: *Solicitud enviada a revision manual*",
            f"*Origen:* {source}",
            f"*Motivo:* {reason}",
            f"*Solicitante:* {requester}",
            f"*Mensaje original:* {original_ref}",
        ]
    )
    if details:
        text += f"\n*Detalle:*\n{_truncate_text(details)}"
    text += f"\n*Solicitud original:*\n```{_truncate_text(original_text)}```"

    try:
        await AsyncWebClient(token=bot_token).chat_postMessage(channel=manual_channel, text=text)
        return True
    except SlackApiError as exc:
        logger.error("Slack manual review forward error: %s", exc.response["error"])
        return False


async def _handle_unsupported_request(
    *,
    source: str,
    reason: str,
    original_text: str,
    original_channel: Optional[str],
    message_ts: Optional[str],
    requester_slack_id: Optional[str] = None,
) -> None:
    thread_message = (
        "⚠️ Esta solicitud no fue procesada automaticamente.\n"
        f"*Motivo:* {reason}\n"
        f"Fue enviada al canal de revision manual `{_get_manual_review_channel_id()}`."
    )
    if original_channel and message_ts:
        await _post_slack_message(original_channel, thread_message, thread_ts=message_ts)

    forwarded = await _forward_to_manual_review(
        source=source,
        reason=reason,
        original_text=original_text,
        original_channel=original_channel,
        message_ts=message_ts,
        requester_slack_id=requester_slack_id,
        details=thread_message,
    )
    if not forwarded and original_channel and message_ts:
        await _post_slack_message(
            original_channel,
            (
                "⚠️ No pude reenviar esta solicitud al canal manual "
                f"`{_get_manual_review_channel_id()}`. Revisa que el bot este agregado "
                "al canal y tenga `chat:write`."
            ),
            thread_ts=message_ts,
        )


async def _post_slack_message(
    channel: str,
    text: str,
    thread_ts: Optional[str] = None,
) -> bool:
    bot_token = _get_slack_bot_token()
    if not bot_token:
        logger.warning("No se pudo publicar en Slack: falta token.")
        return False

    try:
        kwargs = {"channel": channel, "text": text}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        await AsyncWebClient(token=bot_token).chat_postMessage(**kwargs)
        return True
    except SlackApiError as exc:
        logger.error("Slack post message error: %s", exc.response["error"])
        return False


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


def _truncate_text(value: str) -> str:
    text = str(value or "").strip()
    if len(text) <= _MAX_FORWARD_TEXT_LENGTH:
        return text
    return text[: _MAX_FORWARD_TEXT_LENGTH - 30].rstrip() + "\n... [truncado]"


_verifier = SignatureVerifier(_get_slack_signing_secret())
