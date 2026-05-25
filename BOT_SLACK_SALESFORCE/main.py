import json
import logging
import re
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from slack_sdk.signature import SignatureVerifier

try:
    from .config import settings
    from .services.reassignment import handle_request
except ImportError:
    from config import settings
    from services.reassignment import handle_request

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Salesforce Slack Bot",
    description="Base inicial para automatizaciones de Salesforce desde solicitudes en Slack.",
    version="1.0.0",
)

_verifier = SignatureVerifier(settings.slack_signing_secret)

_REQUESTER_LINE_RE = re.compile(
    r"solicitud\s+enviada\s+por[^\n<]*<@([A-Z0-9]+)>",
    re.IGNORECASE,
)
_SLACK_USER_MENTION_RE = re.compile(r"<@([A-Z0-9]+)>")


@app.get("/health")
async def health():
    return {"status": "ok"}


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

    logger.info(
        "Slack event recibido: type=%s channel=%s user=%s subtype=%s text=%r",
        event_type,
        event_channel,
        event_user,
        event_subtype,
        text[:300],
    )

    is_supported_message = event_type == "message" and event_subtype in (None, "bot_message")
    is_thread_reply = bool(event_thread_ts) and event_thread_ts != event_ts

    if is_supported_message and not is_thread_reply:
        background_tasks.add_task(
            handle_request,
            text=text,
            requester_slack_id=_extract_requester_slack_id(text) or event_user,
            channel_id=event_channel,
            message_ts=event_ts,
        )
    else:
        logger.info(
            "Evento ignorado: is_supported_message=%s is_thread_reply=%s subtype=%s",
            is_supported_message,
            is_thread_reply,
            event_subtype,
        )

    return {"ok": True}


def _event_text(event: dict[str, Any]) -> str:
    parts = []
    if event.get("text"):
        parts.append(str(event["text"]))

    for text_part in _iter_slack_text(event.get("blocks", [])):
        if text_part and text_part not in parts:
            parts.append(text_part)

    return "\n".join(parts)


def _extract_requester_slack_id(text: str) -> str | None:
    match = _REQUESTER_LINE_RE.search(text or "")
    if match:
        return match.group(1)

    match = _SLACK_USER_MENTION_RE.search(text or "")
    if match:
        return match.group(1)
    return None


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
