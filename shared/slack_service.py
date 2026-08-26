import logging
from typing import List, Optional

from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError

logger = logging.getLogger(__name__)

EMOJI_REVIEWING = "eyes"
EMOJI_SUCCESS   = "heavy-check-mark"
EMOJI_ERROR     = "x"


class SlackService:
    """
    Wrapper sobre AsyncWebClient que concentra todas las operaciones Slack
    usadas por los bots de reasignación. Recibe el token explícitamente para
    que cada bot pueda usar su propia configuración sin importar settings globales.
    """

    def __init__(self, token: str):
        self.client = AsyncWebClient(token=token)
        self._bot_id: Optional[str] = None

    async def _get_bot_id(self) -> Optional[str]:
        if self._bot_id:
            return self._bot_id
        try:
            result = await self.client.auth_test()
            self._bot_id = result.get("bot_id")
        except SlackApiError as e:
            logger.warning("auth_test error: %s", e.response["error"])
        except Exception as e:
            logger.warning("auth_test error inesperado: %s", e)
        return self._bot_id

    async def get_user_email(self, user_id: str) -> Optional[str]:
        try:
            resp = await self.client.users_info(user=user_id)
            if resp["ok"]:
                return resp["user"]["profile"].get("email")
        except SlackApiError as e:
            logger.error("Slack users_info error para %s: %s", user_id, e.response["error"])
        except Exception as e:
            logger.error("Slack users_info error inesperado para %s: %s", user_id, e)
        return None

    async def get_reaction_names(self, channel: str, ts: str) -> set:
        """Devuelve el conjunto de nombres de reacciones que ya existen en el mensaje."""
        try:
            result = await self.client.reactions_get(channel=channel, timestamp=ts)
            return {r["name"] for r in result.get("message", {}).get("reactions", [])}
        except SlackApiError as e:
            logger.warning("reactions_get error: %s", e.response["error"])
        except Exception as e:
            logger.warning("reactions_get error inesperado: %s", e)
        return set()

    async def add_reaction(self, channel: str, ts: str, emoji: str) -> None:
        try:
            await self.client.reactions_add(channel=channel, timestamp=ts, name=emoji)
        except SlackApiError as e:
            if e.response.get("error") != "already_reacted":
                logger.warning("Slack reactions_add '%s' error: %s", emoji, e.response["error"])
        except Exception as e:
            logger.warning("Slack reactions_add '%s' error inesperado: %s", emoji, e)

    async def remove_reaction(self, channel: str, ts: str, emoji: str) -> None:
        try:
            await self.client.reactions_remove(channel=channel, timestamp=ts, name=emoji)
        except SlackApiError as e:
            if e.response.get("error") != "no_reaction":
                logger.warning("Slack reactions_remove '%s' error: %s", emoji, e.response["error"])
        except Exception as e:
            logger.warning("Slack reactions_remove '%s' error inesperado: %s", emoji, e)

    async def post_message(
        self,
        channel: str,
        text: str,
        thread_ts: Optional[str] = None,
    ) -> bool:
        try:
            kwargs: dict = {"channel": channel, "text": text}
            if thread_ts:
                kwargs["thread_ts"] = thread_ts
            await self.client.chat_postMessage(**kwargs)
            return True
        except SlackApiError as e:
            logger.error("Slack post_message error: %s", e.response["error"])
        except Exception as e:
            logger.error("Slack post_message error inesperado: %s", e)
        return False

    async def post_blocks(
        self,
        channel: str,
        blocks: List[dict],
        text: str = "Resultados",
        thread_ts: Optional[str] = None,
    ) -> None:
        try:
            kwargs: dict = {"channel": channel, "blocks": blocks, "text": text}
            if thread_ts:
                kwargs["thread_ts"] = thread_ts
            await self.client.chat_postMessage(**kwargs)
        except SlackApiError as e:
            logger.error("Slack post_blocks error: %s", e.response["error"])
        except Exception as e:
            logger.error("Slack post_blocks error inesperado: %s", e)

    async def has_bot_reply_in_thread(self, channel: str, thread_ts: str) -> bool:
        """True si ESTE bot ya publicó al menos un mensaje en el hilo (excluyendo el mensaje raíz).

        Compara bot_id para no confundir las respuestas automáticas del Slack Workflow
        ('Tu solicitud fue recibida...') con las respuestas de este bot.
        """
        our_bot_id = await self._get_bot_id()
        try:
            result = await self.client.conversations_replies(
                channel=channel, ts=thread_ts, limit=20
            )
            for msg in result.get("messages", []):
                if msg.get("ts") == thread_ts:
                    continue  # El mensaje raíz es el formulario
                msg_bot_id = msg.get("bot_id")
                if not msg_bot_id:
                    continue
                # Si no podemos confirmar que es nuestro bot, permitimos el post.
                if our_bot_id is not None and msg_bot_id == our_bot_id:
                    return True
            return False
        except SlackApiError as e:
            logger.warning("conversations_replies error: %s", e.response["error"])
            return False  # Si falla la verificación, permitir el post
        except Exception as e:
            logger.warning("conversations_replies error inesperado: %s", e)
            return False

    async def already_finalized(self, channel: str, ts: str) -> bool:
        """True si el bot ya procesó este formulario: tiene reacción final O ya respondió en el hilo.

        Cubre dos escenarios:
        - Reacción final existe: la primera invocación completó (éxito sin post de hilo incluido).
        - Reply en hilo: la primera invocación ya posteó el resultado (procesamiento concurrente).
        """
        existing = await self.get_reaction_names(channel, ts)
        if EMOJI_SUCCESS in existing or EMOJI_ERROR in existing:
            return True
        return await self.has_bot_reply_in_thread(channel, ts)
