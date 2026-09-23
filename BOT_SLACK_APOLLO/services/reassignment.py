import asyncio
import logging
import os as _os
import re
import sys as _sys
import unicodedata
from typing import List, Optional

try:
    from ..config import settings
    from ..models.schemas import ReassignmentResult
    from ..utils.url_parser import build_apollo_url, extract_apollo_records
    from .apollo_client import ApolloClient
except ImportError:
    from config import settings
    from models.schemas import ReassignmentResult
    from services.apollo_client import ApolloClient
    from utils.url_parser import build_apollo_url, extract_apollo_records

try:
    from shared.slack_service import EMOJI_ERROR, EMOJI_REVIEWING, EMOJI_SUCCESS, SlackService
except ImportError:
    _root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    from shared.slack_service import EMOJI_ERROR, EMOJI_REVIEWING, EMOJI_SUCCESS, SlackService

logger = logging.getLogger(__name__)

apollo = ApolloClient()
slack_svc = SlackService(settings.slack_bot_token)

_MAX_CONCURRENT = 5
_TRIGGER_TEXT = "Tipo de Solicitud: Reasignacion de contacto Apollo"
_SLACK_MAILTO_RE = re.compile(r"<mailto:([^|>]+)(?:\|[^>]+)?>")
_OWNER_EMAIL_RE = re.compile(
    r"\bOWNER[\s_-]*EMAIL\b\s*(?:[:=]\s*|-\s*|\s+)"
    r"(?P<email><mailto:[^>]+>|mailto:[^\s,;>]+|[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,})",
    re.IGNORECASE,
)
_OWNER_NAME_RE = re.compile(
    r"^\s*(?:[>*_-]\s*)*OWNER[\s_-]*NAME\b\s*(?:[:=]\s*|-\s*|\s+)(?P<name>[^\r\n]+)",
    re.IGNORECASE | re.MULTILINE,
)
_OBSERVATIONS_LINE_RE = re.compile(
    r"\*?Observaci[oÃ³]n(?:es)?(?:\s+Generales)?\*?\s*:\s*(?P<value>[^\r\n]*)",
    re.IGNORECASE,
)
_FIELD_LINE_RE = re.compile(r"^\s*(?P<label>[^:\r\n]{1,100})\s*:\s*(?P<value>[^\r\n]*)$")
_OWNER_NAME_EMPTY_VALUES = {
    "",
    "n/a",
    "na",
    "no aplica",
    "ninguno",
    "none",
    "sin comentarios",
    "sin observaciones",
    "sin observacion",
    "sin owner",
    "sin propietario",
}


def _normalize(text: str) -> str:
    text = str(text or "")
    normalized = unicodedata.normalize("NFKD", text)
    without_accents = "".join(char for char in normalized if not unicodedata.combining(char))
    text = without_accents
    for source, target in (
        ("Ã¡", "a"),
        ("Ã©", "e"),
        ("Ã­", "i"),
        ("Ã³", "o"),
        ("Ãº", "u"),
        ("Ã", "A"),
        ("Ã‰", "E"),
        ("Ã", "I"),
        ("Ã“", "O"),
        ("Ãš", "U"),
    ):
        text = text.replace(source, target)
    return text.lower()


def is_apollo_reassignment_request(text: str) -> bool:
    return _normalize(_TRIGGER_TEXT) in _normalize(text)


def extract_owner_email_override(text: str) -> Optional[str]:
    match = _OWNER_EMAIL_RE.search(text or "")
    if not match:
        return None
    return _normalize_email(match.group("email"))


def extract_owner_name_override(text: str) -> Optional[str]:
    match = _OWNER_NAME_RE.search(text or "")
    if match:
        return _normalize_owner_name(match.group("name"))

    return _extract_owner_name_from_observations(text)


def build_apollo_reassignment_config(text: str) -> dict:
    return {
        "mode": "records_by_requester_email",
        "owner_name_override": None,
        "owner_email_override": None,
        "owner_override_required": False,
        "allowed_record_types": ("contact",),
    }


def get_request_config(channel_id: Optional[str], text: str) -> Optional[dict]:
    if not channel_id:
        return None

    if channel_id == settings.slack_apollo_request_channel_id and is_apollo_reassignment_request(text):
        return build_apollo_reassignment_config(text)

    if settings.slack_test_channel_id and channel_id == settings.slack_test_channel_id:
        if extract_apollo_records(text):
            return build_apollo_reassignment_config(text)

    return None


def apollo_name_from_email(email: str) -> str:
    username = email.split("@")[0]
    return username.replace(".", " ")


def _normalize_email(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    cleaned = value.strip().strip(".,;")
    match = _SLACK_MAILTO_RE.fullmatch(cleaned)
    if match:
        return match.group(1).strip().strip(".,;")
    if cleaned.startswith("mailto:"):
        return cleaned[7:].strip().strip(".,;")
    return cleaned.strip("<>").strip(".,;")


def _normalize_owner_name(value: Optional[str]) -> Optional[str]:
    if not value:
        return None

    cleaned = re.split(r"\bOWNER[\s_-]*EMAIL\b", value, maxsplit=1, flags=re.IGNORECASE)[0]
    cleaned = re.sub(r"<https?://[^>]+>", "", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = cleaned.strip().strip("*_`.,;:-")
    return " ".join(cleaned.split()) or None


def _extract_owner_name_from_observations(text: str) -> Optional[str]:
    lines = (text or "").splitlines()

    for index, line in enumerate(lines):
        observation_match = _OBSERVATIONS_LINE_RE.search(line)
        if observation_match:
            candidate = _normalize_owner_name(observation_match.group("value"))
            if _is_valid_observation_owner_name(candidate):
                return candidate

            candidate = _extract_owner_name_from_following_lines(lines, index)
            if candidate:
                return candidate
            continue

        match = _FIELD_LINE_RE.match(line)
        if not match:
            continue

        label = _normalize(match.group("label"))
        if "observaciones" not in label:
            continue

        candidate = _normalize_owner_name(match.group("value"))
        if _is_valid_observation_owner_name(candidate):
            return candidate

        candidate = _extract_owner_name_from_following_lines(lines, index)
        if candidate:
            return candidate

    return None


def _extract_owner_name_from_following_lines(lines: list[str], index: int) -> Optional[str]:
    for next_line in lines[index + 1 :]:
        next_line = next_line.strip()
        if not next_line:
            continue
        next_match = _FIELD_LINE_RE.match(next_line)
        if next_match and _looks_like_form_label(next_match.group("label")):
            break
        candidate = _normalize_owner_name(next_line)
        if _is_valid_observation_owner_name(candidate):
            return candidate
        break

    return None


def _looks_like_form_label(value: str) -> bool:
    normalized = _normalize(value)
    return any(
        label in normalized
        for label in (
            "urgencia",
            "area",
            "tipo de solicitud",
            "link",
            "observaciones",
            "owner name",
            "owner_name",
            "owner email",
            "owner_email",
        )
    )


def _is_valid_observation_owner_name(value: Optional[str]) -> bool:
    if not value:
        return False

    normalized = _normalize(value).strip()
    if normalized in _OWNER_NAME_EMPTY_VALUES:
        return False
    if "@" in value or "http://" in value.lower() or "https://" in value.lower():
        return False
    if _looks_like_form_label(value):
        return False

    return True


async def handle_request(
    text: str,
    requester_slack_id: Optional[str],
    channel_id: str,
    message_ts: str,
    owner_name_override: Optional[str] = None,
    owner_email_override: Optional[str] = None,
    owner_override_required: bool = False,
    allowed_record_types: tuple[str, ...] = ("contact",),
    mode: str = "contacts_by_requester",
) -> None:
    # Guarda temprana: si ya existe ✅ o ❌, la primera invocación ya terminó.
    existing = await slack_svc.get_reaction_names(channel_id, message_ts)
    if EMOJI_REVIEWING in existing or EMOJI_SUCCESS in existing or EMOJI_ERROR in existing:
        logger.info("Formulario %s ya finalizado — ignorando invocación duplicada.", message_ts)
        return

    await slack_svc.add_reaction(channel_id, message_ts, EMOJI_REVIEWING)

    try:
        await _process_request(
            text=text,
            requester_slack_id=requester_slack_id,
            channel_id=channel_id,
            message_ts=message_ts,
            owner_name_override=owner_name_override,
            owner_email_override=owner_email_override,
            owner_override_required=owner_override_required,
            allowed_record_types=allowed_record_types,
            mode=mode,
        )
    except Exception as exc:
        # Red de seguridad: sin esto, cualquier error no anticipado (timeout de Apollo,
        # payload con forma inesperada, etc.) deja el mensaje colgado solo con 👀 para siempre,
        # porque BackgroundTasks de FastAPI no reporta la excepción a ningún lado visible.
        logger.exception(
            "Error inesperado procesando solicitud Apollo (channel=%s ts=%s)",
            channel_id,
            message_ts,
        )
        if await slack_svc.already_finalized(channel_id, message_ts):
            return
        await slack_svc.post_message(
            channel_id,
            f"❌ Ocurrió un error inesperado al procesar la solicitud: {exc}",
            thread_ts=message_ts,
        )
        await slack_svc.add_reaction(channel_id, message_ts, EMOJI_ERROR)


async def _process_request(
    text: str,
    requester_slack_id: Optional[str],
    channel_id: str,
    message_ts: str,
    owner_name_override: Optional[str],
    owner_email_override: Optional[str],
    owner_override_required: bool,
    allowed_record_types: tuple[str, ...],
    mode: str,
) -> None:
    all_records = extract_apollo_records(text)
    selected_records = [
        (record_type, record_id)
        for record_type, record_id in all_records
        if record_type in allowed_record_types
    ]
    ignored_count = len(all_records) - len(selected_records)
    record_label = _record_label(allowed_record_types)

    if not selected_records:
        reason = f"No se encontraron links de {record_label} de Apollo en la solicitud."
        await slack_svc.add_reaction(channel_id, message_ts, EMOJI_ERROR)
        await slack_svc.post_message(
            channel_id,
            f"❌ {reason}",
            thread_ts=message_ts,
        )
        return

    if owner_name_override or owner_email_override or owner_override_required:
        new_owner = None
        normalized_owner_email = _normalize_email(owner_email_override)
        if owner_override_required and not owner_name_override and not normalized_owner_email:
            await _fail(
                channel_id,
                message_ts,
                (
                    "No se encontro owner en la solicitud. "
                    "Escribe el nombre del owner en *Observaciones* o envia `OWNER_NAME` / `OWNER_EMAIL`."
                ),
            )
            return
        if owner_name_override:
            new_owner = await apollo.get_user_by_name(owner_name_override)
        if not new_owner and normalized_owner_email:
            new_owner = await apollo.get_user_by_email(normalized_owner_email)
        if not new_owner and owner_override_required:
            await _fail(
                channel_id,
                message_ts,
                (
                    "No se encontro en Apollo el owner indicado en la solicitud. "
                    f"OWNER_NAME probado: *{owner_name_override or 'N/A'}*. "
                    f"OWNER_EMAIL probado: `{normalized_owner_email or 'N/A'}`."
                ),
            )
            return
        if not new_owner:
            await _fail(
                channel_id,
                message_ts,
                (
                    "No se encontro en Apollo el owner configurado para la solicitud. "
                    f"Email probado: `{normalized_owner_email}`. "
                    f"Nombre probado: *{owner_name_override or 'N/A'}*."
                ),
            )
            return
        new_owner_name = new_owner.get("name") or owner_name_override
    else:
        if not requester_slack_id:
            await _fail(
                channel_id,
                message_ts,
                "No se pudo identificar al solicitante en Slack para resolver el owner en Apollo.",
            )
            return

        requester_email = await slack_svc.get_user_email(requester_slack_id)
        if not requester_email:
            await _fail(
                channel_id,
                message_ts,
                "No se pudo obtener el email del usuario de Slack. Verifica que el bot tenga el scope `users:read.email`.",
            )
            return

        requester_email = _normalize_email(requester_email)
        if not requester_email:
            await _fail(
                channel_id,
                message_ts,
                "No se pudo normalizar el email del solicitante obtenido desde Slack.",
            )
            return

        new_owner = await apollo.get_user_by_email(requester_email)

        if not new_owner:
            await _fail(
                channel_id,
                message_ts,
                f"No se encontro un usuario en Apollo con el email de Slack `{requester_email}`.",
            )
            return
        new_owner_name = new_owner.get("name") or requester_email

    new_owner_id: str = new_owner["id"]

    semaphore = asyncio.Semaphore(_MAX_CONCURRENT)

    async def bounded_eval(record_type: str, record_id: str) -> ReassignmentResult:
        async with semaphore:
            try:
                return await _evaluate_and_reassign(record_type, record_id, new_owner_id, new_owner_name)
            except Exception as exc:
                logger.exception("Error inesperado evaluando %s/%s", record_type, record_id)
                return ReassignmentResult(
                    record_id=record_id,
                    record_type=record_type,
                    record_name=record_id,
                    url=build_apollo_url(record_type, record_id),
                    action="error",
                    reason=f"Error inesperado: {exc}",
                )

    tasks = [bounded_eval(record_type, record_id) for record_type, record_id in selected_records]
    results: List[ReassignmentResult] = await asyncio.gather(*tasks)

    has_success = any(result.action == "reassigned" for result in results)
    has_non_success = any(result.action in ("error", "skipped") for result in results)

    if has_non_success:
        error_lines = []

        for result in results:
            if result.action == "error":
                error_lines.append(
                    f"❌ *{result.record_name}* - {result.reason}\n   <{result.url}|Ver registro en Apollo>"
                )
            elif result.action == "skipped":
                error_lines.append(
                    f"⏭️ *{result.record_name}* - {result.reason}\n   <{result.url}|Ver registro en Apollo>"
                )

        success_count = sum(1 for result in results if result.action == "reassigned")
        summary_ok = (
            f"✔️ {success_count} {record_label}(s) reasignado(s) correctamente.\n" if has_success else ""
        )
        thread_msg = (
            f"{summary_ok}"
            f"Los siguientes {record_label}(s) no pudieron ser asignados a *{new_owner_name}*:\n\n"
            + "\n\n".join(error_lines)
        )
        if ignored_count:
            thread_msg += (
                f"\n\n_Nota: {ignored_count} link(s) de Apollo fueron ignorados porque este flujo "
                f"solo procesa {record_label}(s)._"
            )

        if await slack_svc.already_finalized(channel_id, message_ts):
            logger.info(
                "Formulario %s ya finalizado — se omite el post duplicado, pero se "
                "verifica igual la reaccion final.",
                message_ts,
            )
        else:
            await slack_svc.post_message(channel_id, thread_msg, thread_ts=message_ts)
        # La reaccion final SIEMPRE se intenta, incluso si el post se omitio por duplicado.
        # Antes, un `return` temprano aqui dejaba el mensaje colgado solo con 👀 para siempre
        # si already_finalized detectaba (correcta o falsamente, ej. por reactions:read
        # faltante o una carrera con otra invocacion del mismo evento) que "ya habia una
        # respuesta en el hilo" sin que la reaccion final se hubiera llegado a agregar.
        # add_reaction ya es idempotente (Slack ignora already_reacted).
        await slack_svc.add_reaction(
            channel_id, message_ts, EMOJI_SUCCESS if has_success else EMOJI_ERROR
        )
        return

    await slack_svc.add_reaction(channel_id, message_ts, EMOJI_SUCCESS)
    if ignored_count:
        await slack_svc.post_message(
            channel_id,
            f"✔️ Todos los {record_label}(s) fueron asignados a *{new_owner_name}*.\n"
            f"_Nota: {ignored_count} link(s) de Apollo fueron ignorados por no ser {record_label}(s)._",
            thread_ts=message_ts,
        )

    logger.info(
        "Solicitud procesada: mode=%s channel=%s owner=%s total=%s",
        mode,
        channel_id,
        new_owner_name,
        len(results),
    )


def _record_label(allowed_record_types: tuple[str, ...]) -> str:
    if allowed_record_types == ("contact", "account"):
        return "registro"
    if allowed_record_types == ("account",):
        return "cuenta"
    return "contacto"


async def _fail(
    channel_id: str,
    message_ts: str,
    reason: str,
) -> None:
    await slack_svc.add_reaction(channel_id, message_ts, EMOJI_ERROR)
    await slack_svc.post_message(channel_id, f"❌ {reason}", thread_ts=message_ts)


async def _evaluate_and_reassign(
    record_type: str,
    record_id: str,
    new_owner_id: str,
    new_owner_name: str,
) -> ReassignmentResult:
    url = build_apollo_url(record_type, record_id)
    record = await apollo.get_record(record_type, record_id)

    if not record:
        return ReassignmentResult(
            record_id=record_id,
            record_type=record_type,
            record_name="Desconocido",
            url=url,
            action="error",
            reason="No se pudo obtener el registro desde Apollo. Verifica que el link sea valido.",
        )

    record_name: str = record.get("name") or record_id
    owner_id, owner_name, owner_email = apollo.extract_owner_info(record)
    if owner_id and (not owner_name or not owner_email):
        owner_user = await apollo.get_user_by_id(owner_id)
        if owner_user:
            owner_name = owner_name or owner_user.get("name")
            owner_email = owner_email or owner_user.get("email")
    logger.info(
        "Owner actual resuelto para %s/%s: id=%s name=%s email=%s",
        record_type,
        record_id,
        owner_id,
        owner_name,
        owner_email,
    )
    if apollo.is_do_not_contact(record):
        return ReassignmentResult(
            record_id=record_id,
            record_type=record_type,
            record_name=record_name,
            url=url,
            action="skipped",
            reason=(
                "El registro esta marcado como *Don't Contact* o restringido para contacto. "
                "No es posible reasignarlo."
            ),
            previous_owner=owner_name,
        )

    if apollo.has_active_opportunity_really_status(record):
        return ReassignmentResult(
            record_id=record_id,
            record_type=record_type,
            record_name=record_name,
            url=url,
            action="skipped",
            reason=(
                "El registro tiene el status *Active Opportunity Really*. "
                "No es posible reasignarlo."
            ),
            previous_owner=owner_name,
        )

    if record_type == "contact":
        account_id = record.get("account_id")
        if account_id:
            company = await apollo.get_account(account_id)
            if company:
                blocking_status = apollo.get_blocking_account_status(company)
                if blocking_status:
                    return ReassignmentResult(
                        record_id=record_id,
                        record_type=record_type,
                        record_name=record_name,
                        url=url,
                        action="skipped",
                        reason=(
                            f"El contacto no puede ser reasignado porque la empresa "
                            f"tiene Status: *{blocking_status}*."
                        ),
                        previous_owner=owner_name,
                    )

    if apollo.has_recent_ownership_assignment(record):
        return ReassignmentResult(
            record_id=record_id,
            record_type=record_type,
            record_name=record_name,
            url=url,
            action="skipped",
            reason=(
                f"El registro fue asignado hace menos de {settings.inactivity_threshold_days} dias "
                "segun el campo *Last Ownership Assignment Date*. No es posible reasignarlo."
            ),
            previous_owner=owner_name,
        )

    if owner_id == new_owner_id:
        return ReassignmentResult(
            record_id=record_id,
            record_type=record_type,
            record_name=record_name,
            url=url,
            action="skipped",
            reason=f"*{new_owner_name}* ya es el owner de este registro.",
            previous_owner=owner_name,
        )

    success = await apollo.update_owner(record_type, record_id, new_owner_id)
    return ReassignmentResult(
        record_id=record_id,
        record_type=record_type,
        record_name=record_name,
        url=url,
        action="reassigned" if success else "error",
        reason=(
            f"Registro reasignado de *{owner_name or owner_id}* a *{new_owner_name}*."
            if success
            else "Error al actualizar el owner en Apollo (API)."
        ),
        previous_owner=owner_name,
        new_owner=new_owner_name if success else None,
    )
