import httpx

from notifications.domain.models import Channel
from notifications.domain.ports import DeliveryError


class HttpGatewaySender:
    """Generic REST gateway (SMS, push or email provider). Every failure, including timeouts and
    4xx/5xx answers, becomes DeliveryError so the service can retry it."""

    def __init__(self, channel: Channel, url: str, api_key: str = "", timeout: float = 5.0,
                 client: httpx.Client = None):
        self.channel, self.url, self.api_key, self.timeout = channel, url, api_key, timeout
        self.client = client or httpx.Client()

    def send(self, recipient: str, subject: str, body: str) -> None:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            response = self.client.post(
                self.url, json={"to": recipient, "subject": subject, "message": body},
                headers=headers, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise DeliveryError(f"{type(exc).__name__}: {exc}") from exc
        if not response.is_success:
            raise DeliveryError(f"gateway answered HTTP {response.status_code}")
