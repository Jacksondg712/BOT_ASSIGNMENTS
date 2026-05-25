import json
import logging
import re
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from slack_sdk.signature import SignatureVerifier

try:
    from .config import settings
    from .services.reassignment import get_request_config, handle_request
    from .services.slack_service import SlackService
except ImportError:
    from config import settings
    from services.reassignment import get_request_config, handle_request
    from services.slack_service import SlackService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Apollo Owner Reassignment Bot",
    description="Automatiza cambios de owner en Apollo.io desde solicitudes de Slack.",
    version="2.0.0",
)

_verifier = SignatureVerifier(settings.slack_signing_secret)
_manual_slack_svc = SlackService()

_REQUESTER_LINE_RE = re.compile(
    r"solicitud\s+enviada\s+por[^\n<]*<@([A-Z0-9]+)>",
    re.IGNORECASE,
)
_SLACK_USER_MENTION_RE = re.compile(r"<@([A-Z0-9]+)>")


@app.get("/health")
async def health():
    return {"status": "ok"}


def _extract_requester_slack_id(text: str) -> str | None:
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
    event_subtype = event.get("subtype")
    has_bot_id = bool(event.get("bot_id"))
    event_ts = event.get("ts")
    event_thread_ts = event.get("thread_ts")
    requester_slack_id = _extract_requester_slack_id(text) or event_user

    logger.info(
        "Slack event recibido: type=%s channel=%s user=%s subtype=%s text=%r",
        event_type,
        event_channel,
        event_user,
        event_subtype,
        text[:300],
    )

    request_config = get_request_config(event_channel, text)

    is_supported_message = event_type == "message" and event_subtype in (None, "bot_message")
    is_thread_reply = bool(event_thread_ts) and event_thread_ts != event_ts

    if is_supported_message and not is_thread_reply and request_config:
        message_ts = event_ts

        logger.info(
            "Solicitud Apollo detectada: mode=%s user=%s channel=%s ts=%s subtype=%s",
            request_config["mode"],
            requester_slack_id,
            event_channel,
            message_ts,
            event_subtype,
        )

        background_tasks.add_task(
            handle_request,
            text=text,
            requester_slack_id=requester_slack_id,
            channel_id=event_channel,
            message_ts=message_ts,
            owner_name_override=request_config["owner_name_override"],
            owner_email_override=request_config.get("owner_email_override"),
            owner_override_required=request_config.get("owner_override_required", False),
            allowed_record_types=request_config["allowed_record_types"],
            mode=request_config["mode"],
        )
    elif is_supported_message and not is_thread_reply and _extract_request_type_label(text):
        background_tasks.add_task(
            _forward_unsupported_request_to_manual_review,
            text=text,
            channel_id=event_channel,
            message_ts=event_ts,
            requester_slack_id=requester_slack_id,
        )
        logger.info("Solicitud no Apollo reenviada a revision manual.")
    else:
        logger.info(
            "Evento ignorado: is_supported_message=%s is_thread_reply=%s has_bot_id=%s subtype=%s request_config=%s",
            is_supported_message,
            is_thread_reply,
            has_bot_id,
            event_subtype,
            request_config,
        )

    return {"ok": True}


def _extract_request_type_label(text: str) -> str | None:
    for line in (text or "").splitlines():
        match = re.search(r"tipo\s+de\s+solicitud\s*:\s*(?P<value>.+)", line, re.IGNORECASE)
        if match:
            return match.group("value").strip() or None
    return None


async def _forward_unsupported_request_to_manual_review(
    *,
    text: str,
    channel_id: str | None,
    message_ts: str | None,
    requester_slack_id: str | None,
) -> None:
    request_type = _extract_request_type_label(text) or "No detectado"
    await _manual_slack_svc.forward_to_manual_review(
        source="BOT_SLACK_APOLLO",
        reason=f"Tipo de solicitud no soportado por Apollo: {request_type}",
        original_text=text,
        original_channel=channel_id,
        message_ts=message_ts,
        requester_slack_id=requester_slack_id,
    )
