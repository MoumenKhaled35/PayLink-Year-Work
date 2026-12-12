import json
import logging
from pathlib import Path
from typing import Optional
from uuid import UUID

from notifications.domain.models import Contact

log = logging.getLogger("paylink.notifications")


class JsonContactDirectory:
    """Local/demo contact book: {"<customer uuid>": {"phone", "email", "push_token", "locale"}}.
    TODO Student 1: replace with an adapter over the Accounts module."""

    def __init__(self, path: str):
        self.path = Path(path)
        self._mtime, self._data = None, {}

    def _load(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            if self._mtime is not None or not self._data:
                log.warning("contacts file %s not found: nothing can be addressed", self.path)
            self._mtime, self._data = None, {}
            return
        if mtime != self._mtime:
            self._data, self._mtime = json.loads(self.path.read_text()), mtime

    def get(self, customer_id: UUID) -> Optional[Contact]:
        self._load()
        row = self._data.get(str(customer_id))
        if not row:
            return None
        return Contact(phone=row.get("phone"), email=row.get("email"),
                       push_token=row.get("push_token"), locale=row.get("locale", "en"))
