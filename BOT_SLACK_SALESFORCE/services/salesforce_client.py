import logging
import unicodedata
from dataclasses import dataclass
from datetime import date as _date, timedelta
from html import escape
from typing import Any, Iterable, Optional
from xml.etree import ElementTree as ET

import httpx

try:
    from ..config import settings
    from ..utils.url_parser import infer_salesforce_object
except ImportError:
    from config import settings
    from utils.url_parser import infer_salesforce_object

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(15.0)
_SUPPORTED_RECORD_OBJECTS = {"Lead", "Account"}


class SalesforceAuthError(RuntimeError):
    pass


class SalesforceApiError(RuntimeError):
    pass


@dataclass
class SalesforceSession:
    access_token: str
    instance_url: str


def _soql_quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _csv_quoted(values: Iterable[str]) -> str:
    return ", ".join(_soql_quote(value) for value in values)


class SalesforceClient:
    def __init__(self):
        self._base = settings.salesforce_base_url.rstrip("/")
        self._login_url = settings.salesforce_login_url.rstrip("/") or self._base
        self._api_version = settings.salesforce_api_version
        self._session: Optional[SalesforceSession] = None
        self._task_type_field: Optional[str] = None

    async def get_access_token(self) -> Optional[str]:
        session = await self._ensure_session()
        return session.access_token

    async def get_record(
        self,
        record_id: str,
        object_type: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        object_type = self.resolve_object_type(record_id, object_type)
        if not object_type:
            return None

        logger.info("SF get_record: %s/%s", object_type, record_id)
        try:
            records = await self.query_all(
                "SELECT Id, Name, OwnerId, Owner.Name "
                f"FROM {object_type} "
                f"WHERE Id = {_soql_quote(record_id)} "
                "LIMIT 1"
            )
        except Exception:
            logger.exception("SF get_record error: %s/%s", object_type, record_id)
            return None
        if not records:
            logger.info("SF get_record: %s/%s no encontrado", object_type, record_id)
            return None

        record = records[0]
        record["object_type"] = object_type
        return record

    async def find_blocking_opportunity(self, account_id: str) -> Optional[dict[str, Any]]:
        """Retorna la Opportunity que bloquea la reasignacion del Account, si existe.

        Prioridad:
        1. Closed Won con CloseDate en los ultimos 365 dias.
        2. Oportunidad abierta (Stage != Closed Won/Closed Lost) con CloseDate futuro.
        """
        logger.info("SF find_blocking_opportunity: account=%s", account_id)
        one_year_ago = (_date.today() - timedelta(days=365)).isoformat()

        closed_won = await self.query_all(
            "SELECT Id, Name, StageName, CloseDate "
            "FROM Opportunity "
            f"WHERE AccountId = {_soql_quote(account_id)} "
            "AND StageName = 'Closed Won' "
            f"AND CloseDate >= {one_year_ago} "
            "ORDER BY CloseDate DESC "
            "LIMIT 1"
        )
        if closed_won:
            return closed_won[0]

        open_future = await self.query_all(
            "SELECT Id, Name, StageName, CloseDate, CreatedById "
            "FROM Opportunity "
            f"WHERE AccountId = {_soql_quote(account_id)} "
            "AND StageName NOT IN ('Closed Won', 'Closed Lost') "
            "AND CloseDate > TODAY "
            "ORDER BY CloseDate ASC "
            "LIMIT 1"
        )
        return open_future[0] if open_future else None

    async def update_record_owner(
        self,
        record_id: str,
        owner_id: str,
        object_type: Optional[str] = None,
    ) -> bool:
        object_type = self.resolve_object_type(record_id, object_type)
        if not object_type:
            raise SalesforceApiError(f"Objeto Salesforce no soportado para {record_id}")

        logger.info("SF update_record_owner: %s/%s → owner=%s", object_type, record_id, owner_id)
        response = await self._request(
            "PATCH",
            f"/services/data/{self._api_version}/sobjects/{object_type}/{record_id}",
            json={"OwnerId": owner_id},
        )
        return response.status_code == 204

    async def find_recent_owner_activity(
        self,
        record_id: str,
        object_type: str,
        owner_id: str,
        days: int,
    ) -> Optional[dict[str, Any]]:
        logger.info("SF find_recent_owner_activity: %s/%s owner=%s days=%s", object_type, record_id, owner_id, days)
        relation_clause = self._task_relation_clause(record_id, object_type)
        if not relation_clause:
            return None

        task_type_field = await self.get_task_type_field()
        select_fields = self._dedupe_fields(
            [
                "Id",
                "Subject",
                "Status",
                task_type_field,
                "OwnerId",
                "ActivityDate",
                "LastModifiedDate",
            ]
        )
        records = await self.query_all(
            f"SELECT {', '.join(select_fields)} "
            "FROM Task "
            f"WHERE OwnerId = {_soql_quote(owner_id)} "
            f"AND ({relation_clause}) "
            f"AND ActivityDate = LAST_N_DAYS:{int(days)} "
            "ORDER BY ActivityDate DESC NULLS LAST, LastModifiedDate DESC "
            "LIMIT 1"
        )
        for record in records:
            record["TaskTypeValue"] = record.get(task_type_field)
        return records[0] if records else None

    async def get_reassignment_tasks(
        self,
        record_id: str,
        object_type: str,
        task_types: Iterable[str],
        days: int,
    ) -> list[dict[str, Any]]:
        task_types_list = list(task_types)
        logger.info("SF get_reassignment_tasks: %s/%s types=%s days=%s", object_type, record_id, task_types_list, days)
        relation_clause = self._task_relation_clause(record_id, object_type)
        if not relation_clause:
            return []

        task_type_field = await self.get_task_type_field()
        select_fields = self._dedupe_fields(
            [
                "Id",
                "Subject",
                "Status",
                task_type_field,
                "OwnerId",
                "Owner.Name",
                "CreatedById",
                "CreatedBy.Name",
                "CreatedBy.Email",
                "ActivityDate",
                "CreatedDate",
                "LastModifiedDate",
            ]
        )
        records = await self.query_all(
            f"SELECT {', '.join(select_fields)} "
            "FROM Task "
            f"WHERE ({relation_clause}) "
            f"AND {task_type_field} IN ({_csv_quoted(task_types_list)}) "
            f"AND CreatedDate = LAST_N_DAYS:{int(days)} "
            "ORDER BY CreatedDate DESC "
            "LIMIT 100"
        )
        for record in records:
            record["TaskTypeValue"] = record.get(task_type_field)
        return records

    async def get_user(self, user_id: str) -> Optional[dict[str, Any]]:
        logger.info("SF get_user: %s", user_id)
        records = await self.query_all(
            "SELECT Id, Name, Email, IsActive, Title, Profile.Name, UserRole.Name "
            "FROM User "
            f"WHERE Id = {_soql_quote(user_id)} "
            "LIMIT 1"
        )
        return records[0] if records else None

    async def find_active_user(
        self,
        email: Optional[str] = None,
        name: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        logger.info("SF find_active_user: email=%s name=%s", email, name)
        filters = ["IsActive = true"]
        if email:
            filters.append(f"Email = {_soql_quote(email)}")
        if name:
            filters.append(f"Name = {_soql_quote(name)}")
        if len(filters) == 1:
            return None

        records = await self.query_all(
            "SELECT Id, Name, Email, IsActive, Title, Profile.Name, UserRole.Name "
            "FROM User "
            f"WHERE {' AND '.join(filters)} "
            "ORDER BY LastModifiedDate DESC "
            "LIMIT 1"
        )
        return records[0] if records else None

    async def get_task_type_field(self) -> str:
        if self._task_type_field:
            return self._task_type_field

        response = await self._request(
            "GET",
            f"/services/data/{self._api_version}/sobjects/Task/describe",
        )
        fields = response.json().get("fields", [])

        label_match = self._find_field_by_label(fields, {"type of task"})
        name_match = self._find_field_by_name(
            fields,
            ["Type_of_Task__c", "Task_Type__c", "Type"],
        )
        self._task_type_field = label_match or name_match or "Type"
        logger.info("Campo usado para Type of Task: %s", self._task_type_field)
        return self._task_type_field

    async def query_all(self, soql: str) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            f"/services/data/{self._api_version}/query",
            params={"q": soql},
        )
        payload = response.json()
        records = payload.get("records", [])

        next_url = payload.get("nextRecordsUrl")
        while next_url:
            response = await self._request("GET", next_url)
            payload = response.json()
            records.extend(payload.get("records", []))
            next_url = payload.get("nextRecordsUrl")

        return records

    def resolve_object_type(
        self,
        record_id: str,
        object_type: Optional[str] = None,
    ) -> Optional[str]:
        resolved = object_type or infer_salesforce_object(record_id)
        if resolved:
            for supported_object in _SUPPORTED_RECORD_OBJECTS:
                if resolved.lower() == supported_object.lower():
                    return supported_object
        return None

    async def test_connection(self) -> bool:
        await self._ensure_session()
        return True

    async def _ensure_session(self) -> SalesforceSession:
        if self._session:
            return self._session

        if settings.salesforce_client_id and settings.salesforce_client_secret:
            self._session = await self._login_with_oauth_password_flow()
        else:
            self._session = await self._login_with_soap()

        return self._session

    async def _login_with_oauth_password_flow(self) -> SalesforceSession:
        if not settings.salesforce_username or not settings.salesforce_password:
            raise SalesforceAuthError("Faltan credenciales Salesforce.")

        password = settings.salesforce_password + settings.salesforce_security_token
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.post(
                f"{self._login_url}/services/oauth2/token",
                data={
                    "grant_type": "password",
                    "client_id": settings.salesforce_client_id,
                    "client_secret": settings.salesforce_client_secret,
                    "username": settings.salesforce_username,
                    "password": password,
                },
            )

        if response.status_code >= 400:
            logger.error("OAuth Salesforce fallo con status=%s", response.status_code)
            raise SalesforceAuthError("No se pudo autenticar con Salesforce OAuth.")

        payload = response.json()
        return SalesforceSession(
            access_token=payload["access_token"],
            instance_url=payload.get("instance_url", self._base).rstrip("/"),
        )

    async def _login_with_soap(self) -> SalesforceSession:
        if not settings.salesforce_username or not settings.salesforce_password:
            raise SalesforceAuthError("Faltan credenciales Salesforce.")

        password = settings.salesforce_password + settings.salesforce_security_token
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<env:Envelope xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:env="http://schemas.xmlsoap.org/soap/envelope/">'
            "<env:Body>"
            '<n1:login xmlns:n1="urn:partner.soap.sforce.com">'
            f"<n1:username>{escape(settings.salesforce_username)}</n1:username>"
            f"<n1:password>{escape(password)}</n1:password>"
            "</n1:login>"
            "</env:Body>"
            "</env:Envelope>"
        )

        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.post(
                f"{self._login_url}/services/Soap/u/{self._api_version}",
                content=body,
                headers={
                    "Content-Type": "text/xml; charset=UTF-8",
                    "SOAPAction": "login",
                },
            )

        if response.status_code >= 400:
            logger.error("SOAP Salesforce fallo con status=%s", response.status_code)
            raise SalesforceAuthError("No se pudo autenticar con Salesforce SOAP.")

        root = ET.fromstring(response.text)
        session_id = self._find_xml_text(root, "sessionId")
        server_url = self._find_xml_text(root, "serverUrl")
        if not session_id or not server_url:
            fault = self._find_xml_text(root, "faultstring") or "Respuesta SOAP invalida."
            logger.error("SOAP Salesforce sin sessionId/serverUrl: %s", fault)
            raise SalesforceAuthError(f"No se pudo autenticar con Salesforce: {fault}")

        instance_url = server_url.split("/services/Soap/")[0].rstrip("/")
        return SalesforceSession(access_token=session_id, instance_url=instance_url)

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        session = await self._ensure_session()
        url = path if path.startswith("http") else f"{session.instance_url}{path}"
        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {session.access_token}"

        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.request(method, url, headers=headers, **kwargs)

        if response.status_code == 401:
            self._session = None
            session = await self._ensure_session()
            headers["Authorization"] = f"Bearer {session.access_token}"
            url = path if path.startswith("http") else f"{session.instance_url}{path}"
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                response = await client.request(method, url, headers=headers, **kwargs)

        if response.status_code >= 400:
            logger.error(
                "Salesforce API error status=%s body=%s",
                response.status_code,
                response.text[:500],
            )
            raise SalesforceApiError(f"Salesforce API error {response.status_code}")

        return response

    @staticmethod
    def _find_xml_text(root: ET.Element, tag_name: str) -> Optional[str]:
        for element in root.iter():
            if element.tag.endswith(tag_name):
                return element.text
        return None

    @staticmethod
    def _task_relation_clause(record_id: str, object_type: str) -> Optional[str]:
        quoted_id = _soql_quote(record_id)
        if object_type == "Lead":
            return f"WhoId = {quoted_id}"
        if object_type == "Account":
            return f"WhatId = {quoted_id} OR AccountId = {quoted_id}"
        return None

    @staticmethod
    def _dedupe_fields(fields: list[str]) -> list[str]:
        seen = set()
        result = []
        for field in fields:
            if field not in seen:
                seen.add(field)
                result.append(field)
        return result

    @classmethod
    def _find_field_by_label(cls, fields: list[dict], labels: set[str]) -> Optional[str]:
        for field in fields:
            if cls._normalized(field.get("label")) in labels:
                return field.get("name")
        return None

    @staticmethod
    def _find_field_by_name(fields: list[dict], names: list[str]) -> Optional[str]:
        available = {field.get("name") for field in fields}
        for name in names:
            if name in available:
                return name
        return None

    @staticmethod
    def _normalized(value: object) -> str:
        text = unicodedata.normalize("NFKD", str(value or ""))
        without_accents = "".join(char for char in text if not unicodedata.combining(char))
        return " ".join(without_accents.lower().split())
