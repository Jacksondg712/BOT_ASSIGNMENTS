from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class ApolloUser(BaseModel):
    id: str
    name: Optional[str] = None
    email: Optional[str] = None


class ReassignmentResult(BaseModel):
    record_id: str
    record_type: str          # 'contact' | 'account'
    record_name: str
    url: str
    action: str               # 'reassigned' | 'skipped' | 'error'
    reason: str
    previous_owner: Optional[str] = None
    new_owner: Optional[str] = None
