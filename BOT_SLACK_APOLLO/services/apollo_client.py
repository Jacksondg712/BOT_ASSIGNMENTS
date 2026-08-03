import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, List, Optional

import httpx

try:
    from ..config import settings
except ImportError:
    from config import settings

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(15.0)


class ApolloClient:
    def __init__(self):
        self._base = settings.apollo_base_url
        self._headers = {
            "Content-Type": "application/json",
            "Cache-Control": "no-cache",
            "X-Api-Key": settings.apollo_api_key,
        }

    async def get_contact(self, contact_id: str) -> Optional[dict]:
        url = f"{self._base}/contacts/{contact_id}"
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            try:
                resp = await client.get(url, headers=self._headers)
                resp.raise_for_status()
                return resp.json().get("contact")
            except httpx.HTTPStatusError as e:
                logger.error("Apollo GET contact %s -> %s", contact_id, e.response.status_code)
                return None
            except Exception as e:
                logger.error("Apollo GET contact %s error: %s", contact_id, e)
                return None

    async def get_account(self, account_id: str) -> Optional[dict]:
        url = f"{self._base}/accounts/{account_id}"
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            try:
                resp = await client.get(url, headers=self._headers)
                resp.raise_for_status()
                return resp.json().get("account")
            except httpx.HTTPStatusError as e:
                logger.error("Apollo GET account %s -> %s", account_id, e.response.status_code)
                return None
            except Exception as e:
                logger.error("Apollo GET account %s error: %s", account_id, e)
                return None

    async def get_record(self, record_type: str, record_id: str) -> Optional[dict]:
        if record_type == "contact":
            return await self.get_contact(record_id)
        return await self.get_account(record_id)

    async def get_activities(self, record_type: str, record_id: str) -> List[dict]:
        params: dict = {"per_page": 100}
        if record_type == "contact":
            params["contact_id"] = record_id
        else:
            params["account_id"] = record_id

        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            try:
                resp = await client.get(
                    f"{self._base}/activities",
                    headers=self._headers,
                    params=params,
                )
                resp.raise_for_status()
                return resp.json().get("activities", [])
            except Exception as e:
                logger.warning("Apollo GET activities %s/%s error: %s", record_type, record_id, e)
                return []

    async def get_all_users(self) -> List[dict]:
        users: List[dict] = []
        page = 1
        per_page = 100
        max_pages = 20

        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            try:
                while page <= max_pages:
                    resp = await client.get(
                        f"{self._base}/users/search",
                        headers=self._headers,
                        params={"page": page, "per_page": per_page},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    page_users = payload.get("users", [])

                    if not page_users:
                        break

                    users.extend(page_users)

                    if len(page_users) < per_page:
                        break

                    page += 1

                logger.info("Apollo users cargados: total=%s", len(users))
                return users
            except Exception as e:
                logger.error("Apollo GET users error: %s", e)
                return []

    async def get_user_by_email(self, email: str) -> Optional[dict]:
        users = await self.get_all_users()
        email_lower = email.lower()
        for user in users:
            if user.get("email", "").lower() == email_lower:
                return user
        logger.warning("No se encontro usuario Apollo con email '%s'", email)
        return None

    async def get_user_by_name(self, name: str) -> Optional[dict]:
        users = await self.get_all_users()
        name_lower = name.lower().strip()

        for user in users:
            if user.get("name", "").lower().strip() == name_lower:
                return user

        for user in users:
            apollo_name = user.get("name", "").lower().strip()
            if name_lower in apollo_name or apollo_name in name_lower:
                return user

        logger.warning("No se encontro usuario Apollo con nombre '%s' dentro de %s usuarios", name, len(users))
        return None

    async def get_user_by_id(self, user_id: str) -> Optional[dict]:
        if not user_id:
            return None

        users = await self.get_all_users()
        user_id_normalized = str(user_id).strip()

        for user in users:
            if str(user.get("id", "")).strip() == user_id_normalized:
                return user

        logger.warning("No se encontro usuario Apollo con id '%s' dentro de %s usuarios", user_id, len(users))
        return None

    async def update_owner(self, record_type: str, record_id: str, new_owner_id: str) -> bool:
        plural = "contacts" if record_type == "contact" else "accounts"
        url = f"{self._base}/{plural}/{record_id}"
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            try:
                resp = await client.patch(
                    url,
                    headers=self._headers,
                    json={"owner_id": new_owner_id},
                )
                resp.raise_for_status()
                return True
            except httpx.HTTPStatusError as e:
                logger.error(
                    "Apollo PATCH %s/%s owner -> %s: %s",
                    record_type,
                    record_id,
                    e.response.status_code,
                    e.response.text,
                )
                return False
            except Exception as e:
                logger.error("Apollo PATCH %s/%s owner error: %s", record_type, record_id, e)
                return False

    def is_inactive(self, last_activity_date: Optional[str]) -> bool:
        if not last_activity_date:
            return True
        try:
            date_str = last_activity_date.replace("Z", "+00:00")
            last_active = datetime.fromisoformat(date_str)
            if last_active.tzinfo is None:
                last_active = last_active.replace(tzinfo=timezone.utc)
            threshold = datetime.now(timezone.utc) - timedelta(
                days=settings.inactivity_threshold_days
            )
            return last_active < threshold
        except ValueError as e:
            logger.warning("No se pudo parsear last_activity_date '%s': %s", last_activity_date, e)
            return True

    def owner_has_activity(
        self,
        activities: List[dict],
        owner_id: Optional[str],
        owner_name: Optional[str] = None,
        owner_email: Optional[str] = None,
    ) -> bool:
        return self.owner_has_recent_main_activity(activities, owner_id, owner_name, owner_email)

    def owner_has_recent_main_activity(
        self,
        activities: List[dict],
        owner_id: Optional[str],
        owner_name: Optional[str] = None,
        owner_email: Optional[str] = None,
    ) -> bool:
        owner_tokens = self._build_owner_match_tokens(owner_id, owner_name, owner_email)
        if not owner_tokens:
            return False

        now = datetime.now(timezone.utc)
        threshold = now - timedelta(days=settings.inactivity_threshold_days)
        matched_owner_activity_count = 0
        ignored_task_count = 0

        for activity in activities:
            if self._is_task_activity(activity):
                ignored_task_count += 1
                continue

            activity_owner_tokens = self._extract_activity_owner_tokens(activity)
            if not activity_owner_tokens.intersection(owner_tokens):
                continue

            matched_owner_activity_count += 1
            activity_date = self._extract_activity_datetime(activity)
            if activity_date is None:
                logger.info(
                    "Actividad del owner sin fecha reconocible; se ignora para validacion de 30 dias. owner_tokens=%s activity=%s",
                    sorted(owner_tokens),
                    activity,
                )
                continue

            if activity_date > now:
                logger.info(
                    "Actividad futura detectada; no cuenta como actividad reciente. owner_tokens=%s activity_date=%s now=%s",
                    sorted(owner_tokens),
                    activity_date.isoformat(),
                    now.isoformat(),
                )
                continue

            if activity_date >= threshold:
                logger.info(
                    "Actividad reciente detectada para owner_tokens=%s activity_date=%s threshold=%s now=%s",
                    sorted(owner_tokens),
                    activity_date.isoformat(),
                    threshold.isoformat(),
                    now.isoformat(),
                )
                return True

        logger.info(
            "Validacion de actividad owner_tokens=%s total_activities=%s ignored_tasks=%s matched_owner_activities=%s threshold=%s",
            sorted(owner_tokens),
            len(activities),
            ignored_task_count,
            matched_owner_activity_count,
            threshold.isoformat(),
        )
        return False

    def extract_owner_info(self, record: dict) -> tuple[Optional[str], Optional[str], Optional[str]]:
        owner_id = record.get("owner_id")
        owner_obj = record.get("owner")
        owner_email = None
        if isinstance(owner_obj, dict):
            owner_name = owner_obj.get("name") or owner_obj.get("email")
            owner_email = owner_obj.get("email")
        else:
            owner_name = record.get("owner_name")
            owner_email = record.get("owner_email")
        return owner_id, owner_name, owner_email

    def is_do_not_contact(self, record: dict) -> bool:
        restricted_terms = (
            ("dont", "contact"),
            ("do", "not", "contact"),
            ("do", "not", "call"),
            ("dont", "call"),
            ("unsubscribed",),
            ("opt", "out"),
        )
        return self._has_truthy_flag(record, restricted_terms)

    def has_active_opportunity_really_status(self, record: dict) -> bool:
        target_status = "active opportunity really"

        for path, value in self._walk_payload(record):
            normalized_path = self._normalize_text(path)
            normalized_value = self._normalize_text(value)

            if normalized_value == target_status:
                logger.info(
                    "Status 'Active Opportunity Really' detectado en Apollo payload: path=%s value=%r",
                    path,
                    value,
                )
                return True

            if target_status in normalized_path and self._is_truthy_value(value):
                logger.info(
                    "Flag de status 'Active Opportunity Really' detectado en Apollo payload: path=%s value=%r",
                    path,
                    value,
                )
                return True

        return False

    def get_last_ownership_assignment_date(self, record: dict) -> Optional[datetime]:
        target_field = "last ownership assignment date"

        for path, value in self._walk_payload(record):
            normalized_path = self._normalize_text(path)
            normalized_value = self._normalize_text(value)

            if target_field in normalized_path:
                parsed = self._parse_datetime(value)
                if parsed is not None:
                    logger.info(
                        "Last Ownership Assignment Date detectado en Apollo payload: path=%s value=%r",
                        path,
                        value,
                    )
                    return parsed

            if normalized_value == target_field:
                parsed = self._parse_datetime(self._get_labeled_field_value(record, path))
                if parsed is not None:
                    logger.info(
                        "Last Ownership Assignment Date detectado por label en Apollo payload: path=%s",
                        path,
                    )
                    return parsed

        return None

    def has_recent_ownership_assignment(self, record: dict) -> bool:
        last_assignment_date = self.get_last_ownership_assignment_date(record)
        if last_assignment_date is None:
            return False

        threshold = datetime.now(timezone.utc) - timedelta(
            days=settings.inactivity_threshold_days
        )
        return last_assignment_date >= threshold

    def get_blocking_account_status(self, account: dict) -> Optional[str]:
        """Devuelve el nombre legible del status bloqueante de la empresa, o None si no bloquea.

        Bloquea la reasignacion del contacto si la empresa tiene Status:
        Do not contact, Active Opportunity Really, o Active.
        """
        if self.is_do_not_contact(account):
            return "Do not contact"
        if self.has_active_opportunity_really_status(account):
            return "Active Opportunity Really"
        if self._has_active_account_status(account):
            return "Active"
        return None

    def _has_active_account_status(self, account: dict) -> bool:
        """True si el campo de stage/status de la empresa tiene el valor exacto 'Active'."""
        for path, value in self._walk_payload(account):
            if not isinstance(value, str) or not value:
                continue
            normalized_path = self._normalize_text(path)
            normalized_value = self._normalize_text(value)
            if normalized_value == "active" and any(
                kw in normalized_path for kw in ("stage", "status")
            ):
                logger.info(
                    "Status 'Active' detectado en empresa Apollo: path=%s value=%r",
                    path, value,
                )
                return True
        return False

    def _has_truthy_flag(
        self,
        payload: Any,
        key_term_groups: Iterable[tuple[str, ...]],
        excluded_path_terms: Iterable[tuple[str, ...]] = (),
    ) -> bool:
        for path, value in self._walk_payload(payload):
            normalized_path = self._normalize_text(path)
            if not normalized_path:
                continue

            if any(all(term in normalized_path for term in terms) for terms in excluded_path_terms):
                continue

            if any(all(term in normalized_path for term in terms) for terms in key_term_groups):
                if self._is_truthy_value(value):
                    logger.info("Flag detectado en Apollo payload: path=%s value=%r", path, value)
                    return True

        return False

    def _walk_payload(self, value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
        if isinstance(value, dict):
            for key, nested_value in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                yield child_path, nested_value
                yield from self._walk_payload(nested_value, child_path)
        elif isinstance(value, list):
            for index, nested_value in enumerate(value):
                child_path = f"{path}[{index}]"
                yield from self._walk_payload(nested_value, child_path)

    def _is_truthy_value(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value

        if isinstance(value, (int, float)):
            return value != 0

        if isinstance(value, str):
            normalized_value = self._normalize_text(value)
            return normalized_value in {
                "true",
                "yes",
                "y",
                "si",
                "1",
                "active",
                "open",
                "restricted",
            }

        return False

    def _extract_activity_datetime(self, activity: dict) -> Optional[datetime]:
        occurrence_fields = (
            "occurred_at",
            "logged_at",
            "completed_at",
            "activity_date",
            "date",
            "due_at",
            "user_action.created_at",
            "emailer_message.created_at",
            "created_at",
        )
        fallback_fields = (
            "updated_at",
            "user_action.updated_at",
            "emailer_message.updated_at",
        )
        for field_name in occurrence_fields + fallback_fields:
            parsed = self._parse_datetime(self._get_nested_value(activity, field_name))
            if parsed is not None:
                return parsed
        return None

    def _extract_activity_owner_tokens(self, activity: Any) -> set[str]:
        id_candidate_paths = {
            "created_by_user_id",
            "actor_id",
            "sender_id",
            "created_by_user.id",
            "actor.id",
            "sender.id",
            "from.id",
            "user_action.user_id",
            "user_action.created_by_user_id",
            "user_action.actor_id",
            "user_action.sender_id",
            "emailer_message.created_by_user_id",
            "emailer_message.actor_id",
            "emailer_message.sender_id",
            "emailer_message.from.id",
        }
        text_candidate_paths = {
            "created_by_user.name",
            "actor.name",
            "created_by_user.email",
            "actor.email",
            "sender.name",
            "sender.email",
            "from.name",
            "from.email",
            "from_name",
            "from_email",
            "created_by_user_name",
            "actor_name",
            "sender_name",
            "created_by_user_email",
            "actor_email",
            "sender_email",
            "user_action.user.name",
            "user_action.created_by_user.name",
            "user_action.actor.name",
            "user_action.sender.name",
            "user_action.from.name",
            "user_action.user.email",
            "user_action.created_by_user.email",
            "user_action.actor.email",
            "user_action.sender.email",
            "user_action.from.email",
            "emailer_message.created_by_user.name",
            "emailer_message.actor.name",
            "emailer_message.sender.name",
            "emailer_message.from.name",
            "emailer_message.created_by_user.email",
            "emailer_message.actor.email",
            "emailer_message.sender.email",
            "emailer_message.from.email",
            "emailer_message.from_name",
            "emailer_message.from_email",
        }
        normalized_id_candidate_paths = {
            self._normalize_text(path) for path in id_candidate_paths
        }
        normalized_text_candidate_paths = {
            self._normalize_text(path) for path in text_candidate_paths
        }
        found_tokens: set[str] = set()

        for path, value in self._walk_payload(activity):
            normalized_path = self._normalize_text(path)
            if not normalized_path:
                continue

            if normalized_path in normalized_id_candidate_paths and value not in (None, ""):
                found_tokens.add(str(value).strip())
                continue

            if normalized_path in normalized_text_candidate_paths:
                found_tokens.update(self._tokenize_match_value(value))

        return found_tokens

    def _is_task_activity(self, activity: Any) -> bool:
        if not isinstance(activity, dict):
            return False

        type_candidate_paths = {
            "type",
            "activity_type",
            "activity_subtype",
            "kind",
            "category",
            "source",
            "object_type",
            "entity_type",
            "record_type",
            "event_type",
            "user_action.type",
            "user_action.activity_type",
        }

        if isinstance(activity.get("task"), dict):
            return True

        for path in type_candidate_paths:
            normalized_value = self._normalize_text(self._get_nested_value(activity, path))
            if not normalized_value:
                continue
            if normalized_value in {"task", "tasks", "todo", "to do"}:
                return True
            if "task" in normalized_value:
                return True

        return False

    def _build_owner_match_tokens(
        self,
        owner_id: Optional[str],
        owner_name: Optional[str],
        owner_email: Optional[str],
    ) -> set[str]:
        tokens: set[str] = set()
        if owner_id:
            tokens.add(str(owner_id).strip())
        tokens.update(self._tokenize_match_value(owner_name))
        tokens.update(self._tokenize_match_value(owner_email))
        return tokens

    def _tokenize_match_value(self, value: Any) -> set[str]:
        if value in (None, ""):
            return set()

        raw = str(value).strip()
        normalized = self._normalize_text(raw)
        tokens = {raw, normalized}

        if "@" in raw:
            local_part = raw.split("@", 1)[0]
            tokens.add(local_part)
            tokens.add(self._normalize_text(local_part))

        return {token for token in tokens if token}

    def _parse_datetime(self, value: Any) -> Optional[datetime]:
        if not value:
            return None

        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

        try:
            date_str = str(value).replace("Z", "+00:00")
            parsed = datetime.fromisoformat(date_str)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def _get_nested_value(self, payload: Any, path: str) -> Any:
        current = payload
        for part in path.split("."):
            if not isinstance(current, dict):
                return None
            current = current.get(part)
        return current

    def _get_labeled_field_value(self, payload: Any, label_path: str) -> Any:
        if not label_path.endswith(".label"):
            return None

        value_path = label_path[:-6] + ".value"
        return self._get_nested_value(payload, value_path)

    def _normalize_text(self, value: Any) -> str:
        if value is None:
            return ""

        normalized = str(value).lower()
        for source, target in (
            ("á", "a"),
            ("é", "e"),
            ("í", "i"),
            ("ó", "o"),
            ("ú", "u"),
            ("_", " "),
            ("-", " "),
        ):
            normalized = normalized.replace(source, target)

        return " ".join(normalized.split())
