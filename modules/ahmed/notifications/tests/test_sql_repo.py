import os
import tempfile
import unittest
from datetime import timedelta

from sqlalchemy import create_engine

from notifications.adapters.memory_repo import InMemoryNotificationRepository
from notifications.adapters.sql_repo import SqlNotificationRepository
from notifications.domain.models import Notification, Status
from notifications.domain.service import NotificationService
from notifications.tests.helpers import FAST_RETRIES, build, event


def make(key="PaymentCompleted:PAY-1:sms", reference="PAY-1", nid="n1", channel=None):
    from notifications.adapters.fakes import ManualClock
    from notifications.domain.models import Channel
    return Notification(id=nid, dedup_key=key, event_name="PaymentCompleted", reference=reference,
                        customer_id="c1", channel=channel or Channel.SMS, recipient="+20100",
                        subject="", body="hello", created_at=ManualClock().now())


class RepoContract:
    """Both repositories must behave the same (the service only knows the port)."""

    def make_repo(self):
        raise NotImplementedError

    def test_add_if_absent_is_idempotent_on_the_dedup_key(self):
        repo = self.make_repo()
        first, created = repo.add_if_absent(make())
        again, created_again = repo.add_if_absent(make(nid="n2"))
        self.assertEqual((created, created_again, again.id), (True, False, "n1"))

    def test_save_and_get_round_trip_enums_and_timezone_aware_dates(self):
        repo = self.make_repo()
        n, _ = repo.add_if_absent(make())
        n.status, n.retry_count, n.last_error = Status.RETRYING, 2, "gateway down"
        n.next_retry_at = n.created_at + timedelta(seconds=30)
        repo.save(n)
        back = repo.get("n1")
        self.assertEqual((back.status, back.retry_count, back.last_error, back.channel),
                         (Status.RETRYING, 2, "gateway down", n.channel))
        self.assertEqual(back.next_retry_at, n.next_retry_at)
        self.assertIsNotNone(back.next_retry_at.tzinfo)

    def test_due_for_retry_returns_only_retrying_notifications_that_are_due(self):
        repo = self.make_repo()
        n, _ = repo.add_if_absent(make())
        n.status, n.next_retry_at = Status.RETRYING, n.created_at + timedelta(seconds=30)
        repo.save(n)
        self.assertEqual(repo.due_for_retry(n.created_at), [])
        self.assertEqual([x.id for x in repo.due_for_retry(n.created_at + timedelta(seconds=30))],
                         ["n1"])

    def test_by_reference(self):
        repo = self.make_repo()
        repo.add_if_absent(make())
        repo.add_if_absent(make(key="k2", reference="PAY-2", nid="n2"))
        self.assertEqual([n.id for n in repo.by_reference("PAY-2")], ["n2"])


class MemoryRepoTest(RepoContract, unittest.TestCase):
    def make_repo(self):
        return InMemoryNotificationRepository()


class SqlRepoTest(RepoContract, unittest.TestCase):
    def make_repo(self):
        return SqlNotificationRepository(create_engine("sqlite://"))


class UndeliveredSurvivesRestartTest(unittest.TestCase):
    def test_retry_state_and_final_undelivered_are_persisted_across_worker_restarts(self):
        with tempfile.TemporaryDirectory() as d:
            url = f"sqlite:///{os.path.join(d, 'n.db')}"
            c = build(sms_down=True)
            senders = {n.channel: n for n in (c.sms, c.push, c.email)}
            e1 = create_engine(url)
            e2 = create_engine(url)
            try:
                first = NotificationService(
                    SqlNotificationRepository(e1),
                    senders,
                    c.contacts,
                    FAST_RETRIES,
                    clock=c.clock.now,
                )
                first.handle_event(event(c))
                # worker process restarts: new engine, new service, same database
                second = NotificationService(
                    SqlNotificationRepository(e2),
                    first.senders,
                    c.contacts,
                    FAST_RETRIES,
                    clock=c.clock.now,
                )
                for _ in range(10):
                    c.clock.advance(60)
                    second.retry_due()
                sms = [
                    n for n in second.repo.by_reference("PAY-2026-AAAA")
                    if n.channel.value == "sms"
                ]
                self.assertEqual(
                    [(n.status, n.retry_count) for n in sms],
                    [(Status.UNDELIVERED, 3)],
                )
            finally:
                e2.dispose()
                e1.dispose()
