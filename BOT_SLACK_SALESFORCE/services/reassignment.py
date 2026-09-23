import asyncio
import logging
import os as _os
import re
import sys as _sys
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import List, Optional

try:
    from ..config import fco_allowed_assignee_titles, settings
    from ..models.schemas import SalesforceRequestResult
    from ..slack_formatter import format_results_blocks
    from ..utils.url_parser import extract_salesforce_records
    from .salesforce_client import SalesforceApiError, SalesforceAuthError, SalesforceClient
except ImportError:
    from config import fco_allowed_assignee_titles, settings
    from models.schemas import SalesforceRequestResult
    from slack_formatter import format_results_blocks
    from services.salesforce_client import SalesforceApiError, SalesforceAuthError, SalesforceClient
    from utils.url_parser import extract_salesforce_records

try:
    from shared.slack_service import EMOJI_ERROR, EMOJI_REVIEWING, EMOJI_SUCCESS, SlackService
except ImportError:
    _root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    from shared.slack_service import EMOJI_ERROR, EMOJI_REVIEWING, EMOJI_SUCCESS, SlackService

logger = logging.getLogger(__name__)

salesforce = SalesforceClient()
slack_svc = SlackService(settings.slack_bot_token)
_PROCESSING_KEYS: set[str] = set()

_SUPPORTED_TEAMS = {
    "sdr": "SDR",
    "partnership": "Partnership",
    "bussines development": "Business Development",
    "business development": "Business Development",
    "customer success": "Customer Success",
    "e-mkt": "E-mkt",
    "emkt": "E-mkt",
    "e mkt": "E-mkt",
}
_REASSIGNMENT_TEAMS = {"SDR", "Partnership", "Business Development", "Customer Success"}
_NON_SDR_REASSIGNMENT_TEAMS = {"Partnership", "Business Development", "Customer Success"}
_SDR_TASK_TYPES = ("Prospecting", "First Contact Out", "First Contact In")
_NON_SDR_TASK_TYPES = ("Prospecting", "Meeting Scheduled")
_REQUEST_TYPE_REASSIGNMENT = "Reasignacion Lead/Account"
_COMPLETE_STATUSES = {"complete", "completed"}
_NOT_STARTED_STATUSES = {"not started"}
_EMAIL_RE = r"[A-Z0-9._%+\-']+@[A-Z0-9.\-]+\.[A-Z]{2,}"


async def handle_request(
    text: str,
    requester_slack_id: Optional[str],
    channel_id: Optional[str],
    message_ts: Optional[str],
) -> None:
    if not channel_id or not message_ts:
        logger.info("Evento sin channel_id o message_ts. No se ejecuta flujo Salesforce.")
        return

    # Guarda temprana: si ya existe ✅ o ❌, la primera invocación ya terminó.
    _key = f"{channel_id}:{message_ts}"
    if _key in _PROCESSING_KEYS:
        logger.info("Formulario %s ya en proceso — ignorando invocacion duplicada.", message_ts)
        return
    _PROCESSING_KEYS.add(_key)
    existing = await slack_svc.get_reaction_names(channel_id, message_ts)
    if EMOJI_REVIEWING in existing or EMOJI_SUCCESS in existing or EMOJI_ERROR in existing:
        logger.info("Formulario %s ya finalizado — ignorando invocación duplicada.", message_ts)
        _PROCESSING_KEYS.discard(_key)
        return

    await slack_svc.add_reaction(channel_id, message_ts, EMOJI_REVIEWING)

    try:
        await _process_request(text, requester_slack_id, channel_id, message_ts)
    except Exception as exc:
        # Red de seguridad: sin esto, cualquier error no anticipado antes o despues del
        # loop por-registro deja el mensaje colgado solo con 👀 para siempre, porque
        # BackgroundTasks de FastAPI no reporta la excepcion a ningun lado visible.
        logger.exception(
            "Error inesperado procesando solicitud Salesforce (channel=%s ts=%s)",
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
    finally:
        _PROCESSING_KEYS.discard(_key)


async def _process_request(
    text: str,
    requester_slack_id: Optional[str],
    channel_id: str,
    message_ts: str,
) -> None:
    records = extract_salesforce_records(text)
    team = detect_team(text)
    request_type = detect_request_type(text)
    requested_owner_name = None
    requested_owner_email = None
    owner_resolution_error = None
    if not requester_slack_id:
        owner_resolution_error = (
            "No pude identificar al solicitante en Slack desde el campo "
            "`Solicitud enviada por`."
        )
    else:
        requested_owner_email = await slack_svc.get_user_email(requester_slack_id)
        requested_owner_email = _normalize_email(requested_owner_email)
        if not requested_owner_email:
            owner_resolution_error = (
                "No pude obtener el email del solicitante en Slack. "
                "Verifica que el bot tenga el scope `users:read.email`."
            )
    results: List[SalesforceRequestResult] = []
    logger.info(
        "Owner solicitado resuelto desde Slack: slack_user=%r email=%r",
        requester_slack_id,
        requested_owner_email,
    )

    if not records:
        results.append(
            SalesforceRequestResult(
                record_id="N/A",
                record_type="generic",
                record_name="Solicitud Salesforce",
                url="https://salesforce.com",
                action="skipped",
                reason="No detecte URLs de Lead o Account de Salesforce en el mensaje.",
            )
        )
    elif request_type != _REQUEST_TYPE_REASSIGNMENT:
        reason = (
            f"Tipo de solicitud {request_type} detectado, pero este bot solo procesa "
            f"{_REQUEST_TYPE_REASSIGNMENT}."
            if request_type
            else f"No detecte tipo de solicitud {_REQUEST_TYPE_REASSIGNMENT} en el mensaje."
        )
        for record_type, record_id, record_url in records:
            results.append(
                SalesforceRequestResult(
                    record_id=record_id,
                    record_type=record_type,
                    record_name=record_id,
                    url=record_url,
                    action="skipped",
                    reason=reason,
                )
            )
    elif team not in _REASSIGNMENT_TEAMS:
        reason = (
            f"Equipo {team} detectado, pero este bot solo procesa SDR, Partnership, "
            "Business Development y Customer Success."
            if team
            else (
                "No detecte el equipo solicitante. Solo aplico reglas cuando el mensaje "
                "identifica SDR, Partnership, Business Development o Customer Success."
            )
        )
        for record_type, record_id, record_url in records:
            results.append(
                SalesforceRequestResult(
                    record_id=record_id,
                    record_type=record_type,
                    record_name=record_id,
                    url=record_url,
                    action="skipped",
                    reason=reason,
                )
            )
    elif owner_resolution_error:
        for record_type, record_id, record_url in records:
            results.append(
                SalesforceRequestResult(
                    record_id=record_id,
                    record_type=record_type,
                    record_name=record_id,
                    url=record_url,
                    action="error",
                    reason=owner_resolution_error,
                )
            )
    else:
        for record_type, record_id, record_url in records:
            try:
                if team == "SDR":
                    result = await _handle_sdr_record(
                        record_type,
                        record_id,
                        record_url,
                        requested_owner_name=requested_owner_name,
                        requested_owner_email=requested_owner_email,
                    )
                else:
                    result = await _handle_non_sdr_record(
                        team,
                        record_type,
                        record_id,
                        record_url,
                        requested_owner_name=requested_owner_name,
                        requested_owner_email=requested_owner_email,
                    )
                results.append(result)
            except (SalesforceAuthError, SalesforceApiError) as exc:
                logger.exception("Error Salesforce procesando %s", record_id)
                results.append(
                    SalesforceRequestResult(
                        record_id=record_id,
                        record_type=record_type,
                        record_name=record_id,
                        url=record_url,
                        action="error",
                        reason=str(exc),
                    )
                )
            except Exception as exc:
                logger.exception("Error inesperado procesando %s", record_id)
                results.append(
                    SalesforceRequestResult(
                        record_id=record_id,
                        record_type=record_type,
                        record_name=record_id,
                        url=record_url,
                        action="error",
                        reason=f"Error inesperado: {exc}",
                    )
                )

    is_successful = bool(results) and all(result.action == "processed" for result in results)
    if not is_successful:
        if await slack_svc.already_finalized(channel_id, message_ts):
            logger.info(
                "Formulario %s ya finalizado — se omite el post duplicado, pero se "
                "verifica igual la reaccion final.",
                message_ts,
            )
        else:
            blocks = format_results_blocks(results, team or "Salesforce")
            await slack_svc.post_blocks(
                channel_id,
                blocks,
                text="Resultados Salesforce",
                thread_ts=message_ts,
            )
    # La reaccion final SIEMPRE se intenta, incluso si el post se omitio por duplicado.
    # Antes, un `return` temprano aqui dejaba el mensaje colgado solo con 👀 para siempre
    # si already_finalized detectaba (correcta o falsamente, ej. por reactions:read faltante
    # o una carrera con otra invocacion del mismo evento) que "ya habia una respuesta en el
    # hilo" sin que la reaccion final se hubiera llegado a agregar. add_reaction ya es
    # idempotente (Slack ignora already_reacted), asi que repetirla aqui es seguro.
    await slack_svc.add_reaction(channel_id, message_ts, EMOJI_SUCCESS if is_successful else EMOJI_ERROR)


async def _check_account_opportunity_block(
    record_id: str,
    object_type: str,
    record_name: str,
    record_url: str,
    requested_owner_email: Optional[str] = None,
) -> Optional[SalesforceRequestResult]:
    if object_type != "Account":
        return None

    blocking_opp = await salesforce.find_blocking_opportunity(record_id)
    if not blocking_opp:
        return None

    opp_name = blocking_opp.get("Name") or blocking_opp.get("Id", "?")
    stage = blocking_opp.get("StageName", "?")
    close_date_str = blocking_opp.get("CloseDate") or "?"

    if stage == "Closed Won":
        reason = (
            f"Rechazado: la Opportunity '{opp_name}' "
            f"(Stage: {stage}, Close Date: {close_date_str}) "
            "fue ganada en el ultimo ano. No se puede reasignar una cuenta "
            "con una oportunidad Closed Won reciente."
        )
    else:
        # Si el solicitante es quien creo la oportunidad, se permite la asignacion.
        opp_creator_id = blocking_opp.get("CreatedById")
        if opp_creator_id and requested_owner_email:
            requester = await salesforce.find_active_user(email=requested_owner_email)
            if requester and requester.get("Id") == opp_creator_id:
                logger.info(
                    "Oportunidad futura '%s' creada por el mismo solicitante (%s) — se permite la asignacion.",
                    opp_name,
                    requested_owner_email,
                )
                return None
        reason = (
            f"Rechazado: la Opportunity '{opp_name}' "
            f"(Stage: {stage}, Close Date: {close_date_str}) "
            "tiene Close Date futuro. Solo se puede reasignar cuando "
            "no existan oportunidades abiertas con Close Date futuro "
            "creadas por otro usuario."
        )

    return SalesforceRequestResult(
        record_id=record_id,
        record_type=object_type,
        record_name=record_name,
        url=record_url,
        action="skipped",
        reason=reason,
    )


async def _handle_sdr_record(
    record_type: str,
    record_id: str,
    record_url: str,
    requested_owner_name: Optional[str] = None,
    requested_owner_email: Optional[str] = None,
) -> SalesforceRequestResult:
    object_type = salesforce.resolve_object_type(record_id, record_type)
    if object_type not in {"Lead", "Account"}:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=record_type,
            record_name=record_id,
            url=record_url,
            action="skipped",
            reason="SDR solo esta configurado para Leads y Accounts.",
        )

    record = await salesforce.get_record(record_id, object_type)
    if not record:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_id,
            url=record_url,
            action="error",
            reason="No encontre el registro en Salesforce.",
        )

    record_name = record.get("Name") or record_id
    current_owner_id = record.get("OwnerId")
    current_owner_name = _nested_name(record.get("Owner")) or current_owner_id or "desconocido"
    if not current_owner_id:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="error",
            reason="El registro no tiene OwnerId disponible.",
        )


    block = await _check_account_opportunity_block(record_id, object_type, record_name, record_url, requested_owner_email)
    if block:
        return block

    recent_activity = await salesforce.find_recent_owner_activity(
        record_id=record_id,
        object_type=object_type,
        owner_id=current_owner_id,
        days=salesforce_activity_window_days(),
    )
    if recent_activity:
        activity_label = _activity_label(recent_activity)
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="skipped",
            reason=(
                "Rechazado: el Owner actual "
                f"{current_owner_name} tiene Activity en los ultimos "
                f"{salesforce_activity_window_days()} dias ({activity_label})."
            ),
        )

    tasks = await salesforce.get_reassignment_tasks(
        record_id,
        object_type,
        _SDR_TASK_TYPES,
        # Se consulta con la ventana mas amplia (Prospecting) y se filtra por tipo abajo,
        # ya que get_reassignment_tasks aplica un unico rango de dias a todos los tipos.
        days=max(salesforce_activity_window_days(), salesforce_activity_window_days_prospecting()),
    )
    tasks = _filter_tasks_within_type_window(tasks)

    new_owner = await _resolve_sdr_assignment_owner(
        requested_owner_name=requested_owner_name,
        requested_owner_email=requested_owner_email,
    )
    if not new_owner:
        owner_source = _owner_lookup_source(requested_owner_name, requested_owner_email)
        logger.warning("No se resolvio owner solicitado desde Slack: %s", owner_source)
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="error",
            reason=(
                "BOT_SLACK_SALESFORCE: no encontre un usuario activo en Salesforce con "
                f"{owner_source}.{_owner_fallback_note(requested_owner_name, requested_owner_email)}"
            ),
        )

    new_owner_id = new_owner["Id"]
    new_owner_name = new_owner.get("Name") or new_owner_id

    # Camino A: Prospecting Complete + First Contact Out del mismo creador
    candidate = await _find_sdr_owner_candidate(tasks)
    if candidate:
        validation_user = candidate["validation_user"]
        assigned_user = candidate["assigned_user"]
        validation_user_name = validation_user.get("Name") or validation_user.get("Id") or "desconocido"
        assigned_user_name = assigned_user.get("Name") or assigned_user.get("Id") or "desconocido"
        success_reason = (
            f"Asignado a {new_owner_name}. Validado Prospecting Complete de los ultimos "
            f"{salesforce_activity_window_days_prospecting()} dias y First Contact Out de los "
            f"ultimos {salesforce_activity_window_days()} dias, creados por {validation_user_name}. "
            f"Assigned To del FCO validado con titulo permitido: {assigned_user_name}."
        )
    else:
        # Camino B: First Contact In creado por el mismo SDR que solicita
        fci_task = _find_fci_task_by_creator(tasks, new_owner_id)
        if not fci_task:
            return SalesforceRequestResult(
                record_id=record_id,
                record_type=object_type,
                record_name=record_name,
                url=record_url,
                action="skipped",
                reason=await _sdr_validation_rejection_reason(tasks, new_owner_id),
            )
        success_reason = (
            f"Asignado a {new_owner_name}. Validado First Contact In "
            f"de los ultimos {salesforce_activity_window_days()} dias "
            "creado por el mismo SDR solicitante."
        )

    if new_owner_id == current_owner_id:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="processed",
            reason=(
                f"Validado para SDR. El registro ya pertenece a {new_owner_name}; "
                "no fue necesario actualizar OwnerId."
            ),
        )

    updated = await salesforce.update_record_owner(record_id, new_owner_id, object_type)
    if not updated:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="error",
            reason=f"No se pudo asignar el registro a {new_owner_name}.",
        )

    return SalesforceRequestResult(
        record_id=record_id,
        record_type=object_type,
        record_name=record_name,
        url=record_url,
        action="processed",
        reason=success_reason,
    )


async def _handle_non_sdr_record(
    team: str,
    record_type: str,
    record_id: str,
    record_url: str,
    requested_owner_name: Optional[str] = None,
    requested_owner_email: Optional[str] = None,
) -> SalesforceRequestResult:
    object_type = salesforce.resolve_object_type(record_id, record_type)
    if object_type not in {"Lead", "Account"}:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=record_type,
            record_name=record_id,
            url=record_url,
            action="skipped",
            reason=f"{team} solo esta configurado para Leads y Accounts.",
        )

    record = await salesforce.get_record(record_id, object_type)
    if not record:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_id,
            url=record_url,
            action="error",
            reason="No encontre el registro en Salesforce.",
        )

    record_name = record.get("Name") or record_id
    current_owner_id = record.get("OwnerId")
    current_owner_name = _nested_name(record.get("Owner")) or current_owner_id or "desconocido"
    if not current_owner_id:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="error",
            reason="El registro no tiene OwnerId disponible.",
        )


    block = await _check_account_opportunity_block(record_id, object_type, record_name, record_url, requested_owner_email)
    if block:
        return block

    recent_activity = await salesforce.find_recent_owner_activity(
        record_id=record_id,
        object_type=object_type,
        owner_id=current_owner_id,
        days=salesforce_activity_window_days(),
    )
    if recent_activity:
        activity_label = _activity_label(recent_activity)
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="skipped",
            reason=(
                "Rechazado: el Owner actual "
                f"{current_owner_name} tiene Activity en los ultimos "
                f"{salesforce_activity_window_days()} dias ({activity_label})."
            ),
        )

    new_owner = await _resolve_requested_assignment_owner(
        requested_owner_name=requested_owner_name,
        requested_owner_email=requested_owner_email,
    )
    if not new_owner:
        owner_source = _requested_owner_lookup_source(requested_owner_name, requested_owner_email)
        logger.warning("No se resolvio owner solicitado desde Slack: %s", owner_source)
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="error",
            reason=(
                "BOT_SLACK_SALESFORCE: no encontre un usuario activo en Salesforce con "
                f"{owner_source}. Para {team}, el owner solicitante es obligatorio."
            ),
        )

    new_owner_id = new_owner["Id"]
    new_owner_name = new_owner.get("Name") or new_owner_id
    tasks = await salesforce.get_reassignment_tasks(
        record_id,
        object_type,
        _NON_SDR_TASK_TYPES,
        # Se consulta con la ventana mas amplia (Prospecting) y se filtra por tipo abajo,
        # ya que get_reassignment_tasks aplica un unico rango de dias a todos los tipos.
        days=max(salesforce_activity_window_days(), salesforce_activity_window_days_prospecting()),
    )
    tasks = _filter_tasks_within_type_window(tasks)
    candidate = _find_non_sdr_owner_candidate(tasks, new_owner_id)
    if not candidate:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="skipped",
            reason=_non_sdr_validation_rejection_reason(tasks, new_owner_id, new_owner_name, team),
        )

    if new_owner_id == current_owner_id:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="processed",
            reason=(
                f"Validado para {team}. El registro ya pertenece a {new_owner_name}; "
                "no fue necesario actualizar OwnerId."
            ),
        )

    updated = await salesforce.update_record_owner(record_id, new_owner_id, object_type)
    if not updated:
        return SalesforceRequestResult(
            record_id=record_id,
            record_type=object_type,
            record_name=record_name,
            url=record_url,
            action="error",
            reason=f"No se pudo asignar el registro a {new_owner_name}.",
        )

    prospecting_status = candidate["prospecting_task"].get("Status") or "sin status"
    meeting_status = candidate["meeting_task"].get("Status") or "sin status"
    return SalesforceRequestResult(
        record_id=record_id,
        record_type=object_type,
        record_name=record_name,
        url=record_url,
        action="processed",
        reason=(
            f"Asignado a {new_owner_name}. Validado para {team}: Prospecting "
            f"{prospecting_status} y Meeting Scheduled {meeting_status}, ambos asignados "
            "al owner solicitante."
        ),
    )


async def _resolve_sdr_assignment_owner(
    requested_owner_name: Optional[str] = None,
    requested_owner_email: Optional[str] = None,
) -> Optional[dict]:
    if requested_owner_email:
        return await salesforce.find_active_user(email=requested_owner_email)

    return None


async def _resolve_requested_assignment_owner(
    requested_owner_name: Optional[str] = None,
    requested_owner_email: Optional[str] = None,
) -> Optional[dict]:
    if requested_owner_email:
        return await salesforce.find_active_user(email=requested_owner_email)

    return None


def _owner_lookup_source(
    requested_owner_name: Optional[str],
    requested_owner_email: Optional[str],
) -> str:
    if requested_owner_email:
        return f"email de Slack del solicitante `{requested_owner_email}`"
    return "email de Slack del solicitante"


def _owner_fallback_note(
    requested_owner_name: Optional[str],
    requested_owner_email: Optional[str],
) -> str:
    return ""


def _requested_owner_lookup_source(
    requested_owner_name: Optional[str],
    requested_owner_email: Optional[str],
) -> str:
    if requested_owner_email:
        return f"email de Slack del solicitante `{requested_owner_email}`"
    return "email del solicitante en Slack"


async def _find_sdr_owner_candidate(tasks: List[dict]) -> Optional[dict]:
    prospecting_tasks = [
        task
        for task in tasks
        if _normalized(_task_type_value(task)) == "prospecting"
        and _normalized(task.get("Status")) in _COMPLETE_STATUSES
        and _task_creator_id(task)
    ]
    first_contact_tasks = [
        task
        for task in tasks
        if _normalized(_task_type_value(task)) == "first contact out"
        and task.get("OwnerId")
        and _task_creator_id(task)
    ]

    inactive_matches = 0
    for prospecting in prospecting_tasks:
        creator_id = _task_creator_id(prospecting)
        first_contact = next(
            (task for task in first_contact_tasks if _task_creator_id(task) == creator_id),
            None,
        )
        if not first_contact:
            continue

        validation_user = await salesforce.get_user(creator_id)
        assigned_user = await salesforce.get_user(first_contact["OwnerId"])
        if not validation_user or not validation_user.get("IsActive"):
            inactive_matches += 1
            continue
        if not _user_is_active_allowed_fco_assignee(assigned_user):
            inactive_matches += 1
            continue

        return {
            "validation_user": validation_user,
            "assigned_user": assigned_user,
            "prospecting_task": prospecting,
            "first_contact_task": first_contact,
        }

    if inactive_matches:
        logger.info("Se encontraron matches SDR, pero algun usuario no cumple actividad/perfil.")
    return None


def _find_fci_task_by_creator(tasks: List[dict], creator_id: str) -> Optional[dict]:
    return next(
        (
            task for task in tasks
            if _normalized(_task_type_value(task)) == "first contact in"
            and _task_creator_id(task) == creator_id
        ),
        None,
    )


def _find_non_sdr_owner_candidate(tasks: List[dict], requested_owner_id: str) -> Optional[dict]:
    prospecting_tasks = [
        task
        for task in tasks
        if _normalized(_task_type_value(task)) == "prospecting"
        and _task_owner_id(task) == requested_owner_id
        and _normalized(task.get("Status")) in _COMPLETE_STATUSES
    ]
    meeting_tasks = [
        task
        for task in tasks
        if _normalized(_task_type_value(task)) == "meeting scheduled"
        and _task_owner_id(task) == requested_owner_id
        and _normalized(task.get("Status")) in (_COMPLETE_STATUSES | _NOT_STARTED_STATUSES)
    ]

    if not prospecting_tasks or not meeting_tasks:
        return None

    return {
        "prospecting_task": prospecting_tasks[0],
        "meeting_task": meeting_tasks[0],
    }


def _non_sdr_validation_rejection_reason(
    tasks: List[dict],
    requested_owner_id: str,
    requested_owner_name: str,
    team: str,
) -> str:
    prospecting_tasks = [
        task for task in tasks if _normalized(_task_type_value(task)) == "prospecting"
    ]
    meeting_tasks = [
        task for task in tasks if _normalized(_task_type_value(task)) == "meeting scheduled"
    ]
    owner_prospecting = [
        task for task in prospecting_tasks if _task_owner_id(task) == requested_owner_id
    ]
    owner_meeting = [
        task for task in meeting_tasks if _task_owner_id(task) == requested_owner_id
    ]
    both_not_started = _has_not_started_prospecting_and_meeting(
        owner_prospecting,
        owner_meeting,
    )

    reasons: List[str] = []
    if not prospecting_tasks:
        reasons.append(
            "Prospecting: no encontre la tarea relacionada al registro en los ultimos "
            f"{salesforce_activity_window_days_prospecting()} dias."
        )
    elif not owner_prospecting:
        reasons.append(
            f"Prospecting: existe, pero no esta asignada al owner solicitante {requested_owner_name}."
        )
    elif both_not_started:
        pass
    elif not any(_normalized(task.get("Status")) in _COMPLETE_STATUSES for task in owner_prospecting):
        reasons.append(
            "Prospecting: debe estar Complete/Completed para "
            f"{team}; encontre {_task_statuses(owner_prospecting)}."
        )

    if not meeting_tasks:
        reasons.append(
            "Meeting Scheduled: no encontre la tarea relacionada al registro en los ultimos "
            f"{salesforce_activity_window_days()} dias."
        )
    elif not owner_meeting:
        reasons.append(
            "Meeting Scheduled: existe, pero no esta asignada al owner solicitante "
            f"{requested_owner_name}."
        )
    elif both_not_started:
        pass
    elif not any(
        _normalized(task.get("Status")) in (_COMPLETE_STATUSES | _NOT_STARTED_STATUSES)
        for task in owner_meeting
    ):
        reasons.append(
            "Meeting Scheduled: debe estar Complete/Completed o Not Started para "
            f"{team}; encontre {_task_statuses(owner_meeting)}."
        )

    if both_not_started:
        reasons.append(
            "Prospecting y Meeting Scheduled: ambas estan Not Started; en esta condicion no se asigna."
        )

    if not reasons:
        return (
            f"No se pudo validar la combinacion requerida para {team}: Prospecting "
            "Complete/Completed y Meeting Scheduled Complete/Completed o Not Started, ambas "
            f"asignadas a {requested_owner_name}."
        )

    return "\n".join(f"- {reason}" for reason in reasons)


def _has_not_started_prospecting_and_meeting(
    prospecting_tasks: List[dict],
    meeting_tasks: List[dict],
) -> bool:
    return bool(
        prospecting_tasks
        and meeting_tasks
        and any(_normalized(task.get("Status")) in _NOT_STARTED_STATUSES for task in prospecting_tasks)
        and any(_normalized(task.get("Status")) in _NOT_STARTED_STATUSES for task in meeting_tasks)
    )


async def _sdr_validation_rejection_reason(tasks: List[dict], requester_sf_id: Optional[str] = None) -> str:
    prospecting_tasks = [
        task for task in tasks if _normalized(_task_type_value(task)) == "prospecting"
    ]
    first_contact_tasks = [
        task for task in tasks if _normalized(_task_type_value(task)) == "first contact out"
    ]
    valid_prospecting = [
        task
        for task in prospecting_tasks
        if _normalized(task.get("Status")) in _COMPLETE_STATUSES and _task_creator_id(task)
    ]
    valid_first_contact = [
        task
        for task in first_contact_tasks
        if task.get("OwnerId") and _task_creator_id(task)
    ]

    reasons: List[str] = []
    if not valid_prospecting:
        reasons.append(f"Prospecting: {_invalid_prospecting_reason(prospecting_tasks)}")
    if not valid_first_contact:
        reasons.append(f"First Contact Out: {_invalid_first_contact_reason(first_contact_tasks)}")

    if valid_prospecting and valid_first_contact:
        match = next(
            (
                (prospecting, first_contact)
                for prospecting in valid_prospecting
                for first_contact in valid_first_contact
                if _task_creator_id(prospecting) == _task_creator_id(first_contact)
            ),
            None,
        )
        if not match:
            reasons.append(
                "Prospecting + FCO: no fueron creados por el mismo usuario."
            )
        else:
            prospecting, first_contact = match
            validation_user = await salesforce.get_user(_task_creator_id(prospecting))
            assigned_user = await salesforce.get_user(first_contact["OwnerId"])
            if not validation_user or not validation_user.get("IsActive"):
                reasons.append(
                    "Prospecting: el creador de la tarea no esta activo en Salesforce."
                )
            if not assigned_user or not assigned_user.get("IsActive"):
                reasons.append(
                    "First Contact Out: el Assigned To no esta activo en Salesforce."
                )
            elif not _user_has_allowed_fco_assignee_title(assigned_user):
                reasons.append(
                    "First Contact Out: el Assigned To debe tener titulo "
                    f"{_allowed_fco_assignee_titles_label()}."
                )

    fci_tasks = [task for task in tasks if _normalized(_task_type_value(task)) == "first contact in"]
    if not fci_tasks:
        reasons.append(
            f"First Contact In: no hay tarea en los ultimos {salesforce_activity_window_days()} dias."
        )
    elif requester_sf_id and not any(_task_creator_id(task) == requester_sf_id for task in fci_tasks):
        reasons.append("First Contact In: no fue creada por el SDR solicitante.")

    if not reasons:
        return "No se cumplieron las condiciones requeridas para SDR."

    return "\n".join(f"- {reason}" for reason in reasons)


def _invalid_prospecting_reason(tasks: List[dict]) -> str:
    if not tasks:
        return f"no hay tarea en los ultimos {salesforce_activity_window_days_prospecting()} dias."

    statuses = _task_statuses(tasks)
    if not any(_normalized(task.get("Status")) in _COMPLETE_STATUSES for task in tasks):
        return f"status debe ser Complete; encontre {statuses}."

    return "existe pero no tiene creador disponible."


def _invalid_first_contact_reason(tasks: List[dict]) -> str:
    if not tasks:
        return f"no hay tarea en los ultimos {salesforce_activity_window_days()} dias."

    if not any(task.get("OwnerId") for task in tasks):
        return "debe tener Assigned To disponible."

    return "existe pero no tiene creador disponible."


def _task_statuses(tasks: List[dict]) -> str:
    statuses = sorted({str(task.get("Status") or "sin status") for task in tasks})
    return ", ".join(statuses)


def detect_team(text: str) -> Optional[str]:
    field_team = _extract_team_from_field(text)
    if field_team:
        return field_team

    normalized = _normalized(text)
    for alias, label in _SUPPORTED_TEAMS.items():
        pattern = rf"(^|[^a-z0-9]){re.escape(alias)}([^a-z0-9]|$)"
        if re.search(pattern, normalized):
            return label
    return None


def _extract_team_from_field(text: str) -> Optional[str]:
    for line in (text or "").splitlines():
        if ":" not in line:
            continue

        label, value = line.split(":", 1)
        normalized_label = _normalized_for_match(label)
        if normalized_label not in {
            "area",
            "b2b area",
            "a que departamento perteneces",
            "que departamento perteneces",
        }:
            continue

        return _canonical_team(value)

    return None


def _canonical_team(value: object) -> Optional[str]:
    normalized = _normalized(value)
    for alias, label in _SUPPORTED_TEAMS.items():
        pattern = rf"(^|[^a-z0-9]){re.escape(alias)}([^a-z0-9]|$)"
        if re.search(pattern, normalized):
            return label
    return None


def detect_request_type(text: str) -> Optional[str]:
    normalized = _normalized_for_match(text)
    if "reasignacion lead account" in normalized:
        return _REQUEST_TYPE_REASSIGNMENT
    return None


def extract_owner_name(text: str) -> Optional[str]:
    return (
        _extract_owner_field_value(text, "OWNER_NAME")
        or _extract_observations_owner_name(text)
    )


def extract_owner_email(text: str) -> Optional[str]:
    pattern = rf"\bOWNER_EMAIL\b[\s*_`~]*[:=\-]?[\s*_`~]*(?:<mailto:)?({_EMAIL_RE})"
    match = re.search(pattern, text or "", flags=re.IGNORECASE)
    if not match:
        return None
    return match.group(1).strip().lower()


def _extract_owner_field_value(text: str, field_name: str) -> Optional[str]:
    pattern = rf"\b{re.escape(field_name)}\b[\s*_`~]*[:=\-]?[\s*_`~]*(.+)"
    match = re.search(pattern, text or "", flags=re.IGNORECASE)
    if not match:
        return None

    value = match.group(1).splitlines()[0].strip()
    value = re.split(r"\s+\bOWNER_(?:NAME|EMAIL)\b[\s*_`~]*[:=\-]?", value, maxsplit=1, flags=re.IGNORECASE)[0]
    value = value.strip(" \t*_`~")
    return value or None


def _extract_observations_owner_name(text: str) -> Optional[str]:
    lines = [line.strip() for line in (text or "").splitlines()]
    for index, line in enumerate(lines):
        match = re.search(
            r"\bObservaciones(?:\s+Generales)?\b[\s*_`~]*[:=\-]?[\s*_`~]*(.*)",
            line,
            flags=re.IGNORECASE,
        )
        if not match:
            continue

        value = match.group(1).strip(" \t*_`~")
        if _looks_like_owner_name(value):
            return value

        for next_line in lines[index + 1 :]:
            value = next_line.strip(" \t*_`~")
            if _looks_like_owner_name(value):
                return value

    return None


def _looks_like_owner_name(value: str) -> bool:
    normalized = _normalized(value)
    if not normalized:
        return False

    rejected_fragments = {
        "por favor",
        "asignar",
        "cuenta",
        "lead",
        "account",
        "mi nombre",
        "mombre",
        "gracias",
    }
    if any(fragment in normalized for fragment in rejected_fragments):
        return False

    words = normalized.split()
    if not 2 <= len(words) <= 5:
        return False

    return bool(re.fullmatch(r"[a-z]+(?: [a-z]+){1,4}", normalized))


def salesforce_activity_window_days() -> int:
    return max(1, int(settings.salesforce_activity_window_days))


def salesforce_activity_window_days_prospecting() -> int:
    return max(1, int(settings.salesforce_activity_window_days_prospecting))


def _parse_salesforce_datetime(value: object) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    # Salesforce devuelve offsets sin ":" (ej. +0000); fromisoformat los acepta
    # desde Python 3.11, pero normalizamos por si se corre en una version anterior.
    match = re.match(r"^(.*[+-]\d{2})(\d{2})$", text)
    if match:
        text = f"{match.group(1)}:{match.group(2)}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        logger.warning("No se pudo parsear fecha de Salesforce '%s'", value)
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _filter_tasks_within_type_window(tasks: List[dict]) -> List[dict]:
    """Aplica la ventana de dias correcta por tipo de tarea.

    get_reassignment_tasks consulta con la ventana mas amplia (la de Prospecting)
    para no perder tareas Prospecting validas de hasta N dias. Aqui se descartan
    las tareas que NO son Prospecting pero cayeron fuera de la ventana estandar
    (activity_window_days), que es mas angosta.
    """
    prospecting_days = salesforce_activity_window_days_prospecting()
    base_days = salesforce_activity_window_days()
    if prospecting_days <= base_days:
        return tasks

    threshold = datetime.now(timezone.utc) - timedelta(days=base_days)
    filtered = []
    for task in tasks:
        if _normalized(_task_type_value(task)) == "prospecting":
            filtered.append(task)
            continue
        created = _parse_salesforce_datetime(task.get("CreatedDate"))
        if created is None or created >= threshold:
            filtered.append(task)
    return filtered


def _normalize_email(value: Optional[str]) -> Optional[str]:
    if not value:
        return None

    cleaned = str(value).strip().strip(".,;").strip("<>")
    if cleaned.startswith("mailto:"):
        cleaned = cleaned[7:]
    if "|" in cleaned:
        cleaned = cleaned.split("|", 1)[0]
    return cleaned.strip().strip(".,;").lower() or None


def _normalized(value: object) -> str:
    return re.sub(r"\s+", " ", _without_accents(value)).strip().lower()


def _normalized_for_match(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _without_accents(value).lower()).strip()


def _without_accents(value: object) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(char for char in normalized if not unicodedata.combining(char))


def _nested_name(value: object) -> Optional[str]:
    if isinstance(value, dict):
        return value.get("Name")
    return None


def _task_type_value(task: dict) -> object:
    if task.get("TaskTypeValue"):
        return task["TaskTypeValue"]
    for key in ("Type", "Type_of_Task__c", "Task_Type__c"):
        if task.get(key):
            return task[key]
    for key, value in task.items():
        normalized_key = _normalized_for_match(key)
        if "type task" in normalized_key or "task type" in normalized_key:
            if value:
                return value
    return None


def _task_creator_id(task: dict) -> Optional[str]:
    return task.get("CreatedById")


def _task_owner_id(task: dict) -> Optional[str]:
    return task.get("OwnerId")


def _user_is_active_allowed_fco_assignee(user: Optional[dict]) -> bool:
    return bool(user and user.get("IsActive") and _user_has_allowed_fco_assignee_title(user))


def _user_has_allowed_fco_assignee_title(user: dict) -> bool:
    labels = [
        user.get("Title"),
        _nested_name(user.get("Profile")),
        _nested_name(user.get("UserRole")),
    ]
    allowed_titles = _allowed_fco_assignee_titles()
    return any(_normalized(label) in allowed_titles for label in labels)


def _allowed_fco_assignee_titles() -> set[str]:
    return {_normalized(title) for title in fco_allowed_assignee_titles if title.strip()}


def _allowed_fco_assignee_titles_label() -> str:
    titles = [
        title.strip()
        for title in fco_allowed_assignee_titles
        if title.strip()
    ]
    if len(titles) <= 1:
        return titles[0] if titles else "un titulo permitido"

    return f"{', '.join(titles[:-1])} o {titles[-1]}"


def _activity_label(activity: dict) -> str:
    pieces = [
        activity.get("TaskTypeValue") or activity.get("Type") or "Task",
        activity.get("Status"),
        activity.get("ActivityDate") or activity.get("LastModifiedDate"),
    ]
    return " / ".join(str(piece) for piece in pieces if piece)


