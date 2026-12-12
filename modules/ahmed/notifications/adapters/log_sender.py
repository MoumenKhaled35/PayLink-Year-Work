import logging

from notifications.domain.models import Channel

log = logging.getLogger("paylink.notifications.gateway")


class LogSender:
    """Development gateway: writes the message to the log instead of calling a provider."""

    def __init__(self, channel: Channel):
        self.channel = channel

    def send(self, recipient: str, subject: str, body: str) -> None:
        log.info("[%s] to=***%s subject=%r body=%r", self.channel.value, recipient[-3:],
                 subject, body)
