from typing import Optional

from pydantic import BaseModel


class SalesforceUser(BaseModel):
    id: str
    name: Optional[str] = None
    email: Optional[str] = None


class SalesforceRequestResult(BaseModel):
    record_id: str
    record_type: str
    record_name: str
    url: str
    action: str
    reason: str
