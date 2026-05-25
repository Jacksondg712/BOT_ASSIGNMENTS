import logging
from typing import Optional, List

from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError

try:
    from ..config import settings
except ImportError:
    from config import settings

logger = logging.getLogger(__name__)

# Emojis usados como reacciones en el flujo
EMOJI_REVIEWING = "eyes"              # 👀 — en revisión
EMOJI_SUCCESS   = "heavy-check-mark" # ✔️ — reasignado sin problemas
EMOJI_ERROR     = "x"                # ❌ — con error o impedimento

_MAX_FORWARD_TEXT_LENGTH = 2800


class SlackService:
    def __init__(self):
        self.client = AsyncWebClient(token=settings.slack_bot_token)

    # ------------------------------------------------------------------
    # Usuarios
    # ------------------------------------------------------------------

    async def get_user_email(self, user_id: str) -> Optional[str]:
        """Obtiene el email del perfil de un usuario de Slack."""
        try:
            resp = await self.client.users_info(user=user_id)
            if resp["ok"]:
                return resp["user"]["profile"].get("email")
        except SlackApiError as e:
            logger.error("Slack users_info error para %s: %s", user_id, e.response["error"])
        return None

    # ------------------------------------------------------------------
    # Reacciones (emojis sobre mensajes)
    # ------------------------------------------------------------------

    async def add_reaction(self, channel: str, ts: str, emoji: str) -> None:
        """
        Agrega una reacción (emoji) al mensaje identificado por channel + ts.
        `emoji` es el nombre sin colons, "eyes", "heavy-check-mark", "x".
        """
        try:
            await self.client.reactions_add(channel=channel, timestamp=ts, name=emoji)
        except SlackApiError as e:
            # 'already_reacted' no es un error real — ignorarlo
            if e.response.get("error") != "already_reacted":
                logger.warning("Slack reactions_add '%s' error: %s", emoji, e.response["error"])

    async def remove_reaction(self, channel: str, ts: str, emoji: str) -> None:
        """
        Quita una reacción del mensaje. Si no existía, lo ignora silenciosamente.
        """
        try:
            await self.client.reactions_remove(channel=channel, timestamp=ts, name=emoji)
        except SlackApiError as e:
            if e.response.get("error") != "no_reaction":
                logger.warning("Slack reactions_remove '%s' error: %s", emoji, e.response["error"])

    # ------------------------------------------------------------------
    # Mensajes
    # ------------------------------------------------------------------

    # async def post_message(
    #     self,
    #     channel: str,
    #     text: str,
    #     thread_ts: Optional[str] = None,
    # ) -> bool:
    #     """Publica un mensaje de texto plano en un canal (opcionalmente en un hilo)."""
    #     try:
    #         kwargs = {"channel": channel, "text": text}
    #         if thread_ts:
    #             kwargs["thread_ts"] = thread_ts
    #         await self.client.chat_postMessage(**kwargs)
    #         return True
    #     except SlackApiError as e:
    #         logger.error("Slack post_message error: %s", e.response["error"])
    #         return False

    async def forward_to_manual_review(
        self,
        *,
        source: str,
        reason: str,
        original_text: str,
        original_channel: Optional[str],
        message_ts: Optional[str],
        requester_slack_id: Optional[str] = None,
        details: Optional[str] = None,
    ) -> bool:
        manual_channel = settings.slack_manual_review_channel_id.strip()
        if not manual_channel:
            logger.info("Canal de revision manual no configurado. No se reenvia solicitud.")
            return False

        requester = f"<@{requester_slack_id}>" if requester_slack_id else "No identificado"
        original_ref = (
            f"<#{original_channel}> / `{message_ts}`"
            if original_channel and message_ts
            else "No disponible"
        )
        pieces = [
            ":warning: *Solicitud enviada a revision manual*",
            f"*Origen:* {source}",
            f"*Motivo:* {reason}",
            f"*Solicitante:* {requester}",
            f"*Mensaje original:* {original_ref}",
        ]
        if details:
            pieces.append(f"*Detalle del rechazo:*\n{_truncate_text(details)}")
        pieces.append(f"*Solicitud original:*\n```{_truncate_text(original_text)}```")

        return await self.post_message(manual_channel, "\n".join(pieces))

    async def post_blocks(
        self,
        channel: str,
        blocks: List[dict],
        text: str = "Resultados de reasignación Apollo",
        thread_ts: Optional[str] = None,
    ) -> None:
        """Publica un mensaje con Block Kit en un canal."""
        try:
            kwargs = {"channel": channel, "blocks": blocks, "text": text}
            if thread_ts:
                kwargs["thread_ts"] = thread_ts
            await self.client.chat_postMessage(**kwargs)
        except SlackApiError as e:
            logger.error("Slack post_blocks error: %s", e.response["error"])


def _truncate_text(value: str) -> str:
    text = str(value or "").strip()
    if len(text) <= _MAX_FORWARD_TEXT_LENGTH:
        return text
    return text[: _MAX_FORWARD_TEXT_LENGTH - 30].rstrip() + "\n... [truncado]"
