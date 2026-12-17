"""Command pattern: each unit of work (send to biller, re-query) is an object that can be
executed now, or scheduled for later and retried by a worker (Celery, thread, test scheduler)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class Command(ABC):
    @abstractmethod
    def execute(self) -> None: ...


@dataclass
class SendToBillerCommand(Command):
    service: "object"
    reference: str

    def execute(self) -> None:
        self.service.send_to_biller(self.reference)


@dataclass
class RequeryBillerCommand(Command):
    service: "object"
    reference: str
    attempt: int  # 1, 2 or 3

    def execute(self) -> None:
        self.service.requery(self.reference, self.attempt)
