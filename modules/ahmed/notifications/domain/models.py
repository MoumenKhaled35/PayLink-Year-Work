from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


class Channel(str, Enum):
    SMS = "sms"
    PUSH = "push"
    EMAIL = "email"


class Status(str, Enum):
    PENDING = "pending"          # saved, not attempted yet
    RETRYING = "retrying"        # last attempt failed, another one is scheduled
    DELIVERED = "delivered"
    UNDELIVERED = "undelivered"  # first attempt + 3 retries failed (FR-23)


@dataclass(frozen=True)
class Contact:
    phone: Optional[str] = None
    email: Optional[str] = None
    push_token: Optional[str] = None
    locale: str = "en"

    def address_for(self, channel: Channel) -> Optional[str]:
        return {Channel.SMS: self.phone, Channel.EMAIL: self.email,
                Channel.PUSH: self.push_token}[channel]


@dataclass
class Notification:
    id: str
    dedup_key: str               # "<event name>:<payment reference>:<channel>"
    event_name: str
    reference: str
    customer_id: str
    channel: Channel
    recipient: str
    subject: str
    body: str
    created_at: datetime
    status: Status = Status.PENDING
    retry_count: int = 0
    last_error: str = ""
    delivered_at: Optional[datetime] = None
    next_retry_at: Optional[datetime] = None
