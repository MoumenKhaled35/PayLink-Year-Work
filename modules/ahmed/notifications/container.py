"""Composition root of the notifications worker. Everything comes from environment variables:
REDIS_URL, DATABASE_URL, CONTACTS_FILE, {SMS,PUSH,EMAIL}_GATEWAY_URL / _GATEWAY_KEY,
NOTIFY_MAX_RETRIES, NOTIFY_RETRY_DELAYS ("30,120,600"), HEARTBEAT_FILE, MAX_DELIVERIES."""
from sqlalchemy import create_engine

from broker.redis_streams import RedisStreamsConsumer, redis_client
from broker.worker import DEFAULT_HEARTBEAT, Worker
from notifications.adapters.contacts import JsonContactDirectory
from notifications.adapters.http_sender import HttpGatewaySender
from notifications.adapters.log_sender import LogSender
from notifications.adapters.sql_repo import SqlNotificationRepository
from notifications.consumer import handlers_for
from notifications.domain.models import Channel
from notifications.domain.service import NotificationConfig, NotificationService


def _sender(channel: Channel, env: dict):
    url = env.get(f"{channel.name}_GATEWAY_URL")
    if not url:
        return LogSender(channel)
    return HttpGatewaySender(channel, url, env.get(f"{channel.name}_GATEWAY_KEY", ""),
                             float(env.get("GATEWAY_TIMEOUT_SECONDS", 5)))


def build_notification_service(env: dict, clock=None) -> NotificationService:
    config = NotificationConfig(
        max_retries=int(env.get("NOTIFY_MAX_RETRIES", 3)),
        retry_delays_seconds=tuple(int(x) for x in env.get("NOTIFY_RETRY_DELAYS", "30,120,600")
                                   .split(",")))
    repo = SqlNotificationRepository(create_engine(env.get("DATABASE_URL",
                                                           "sqlite:///notifications.db")))
    contacts = JsonContactDirectory(env.get("CONTACTS_FILE", "contacts.json"))
    return NotificationService(repo, {ch: _sender(ch, env) for ch in Channel}, contacts, config,
                               clock=clock)


def build_notifications_worker(env: dict, redis_client_=None):
    return _build(env, redis_client_)


def _build(env, client):
    client = client or redis_client(env["REDIS_URL"], timeout=None)
    service = build_notification_service(env)
    consumer = RedisStreamsConsumer(
        client, group="notifications", consumer=env.get("HOSTNAME", "notifications-1"),
        handlers=handlers_for(service), max_deliveries=int(env.get("MAX_DELIVERIES", 5)),
        min_idle_ms=int(env.get("MIN_IDLE_MS", 30_000)), start_id=env.get("STREAM_START_ID", "0"))
    consumer.ensure_group()
    worker = Worker(poll=lambda: consumer.poll_once(block_ms=1000), ticks=[service.retry_due],
                    heartbeat_path=env.get("HEARTBEAT_FILE", DEFAULT_HEARTBEAT))
    return worker, service
