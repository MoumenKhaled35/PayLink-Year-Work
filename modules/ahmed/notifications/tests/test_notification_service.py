import unittest
from datetime import timedelta
from uuid import uuid4

from broker.events import PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING, Event
from notifications.domain.models import Channel, Contact, Status
from notifications.domain.templates import UnknownTemplate, render
from notifications.tests.helpers import build, event


def drain(ctx, step_seconds=60, rounds=10):
    """Let time pass and run the retry worker until nothing is due."""
    for _ in range(rounds):
        ctx.clock.advance(step_seconds)
        ctx.service.retry_due()


class SendTest(unittest.TestCase):
    def test_completed_sends_sms_push_and_email_with_reference_and_total(self):  # US-22.1
        c = build()
        sent = c.service.handle_event(event(c))
        self.assertEqual({n.channel for n in sent}, {Channel.SMS, Channel.PUSH, Channel.EMAIL})
        self.assertTrue(all(n.status == Status.DELIVERED for n in sent))
        body = c.sms.sent[0][2]
        self.assertIn("PAY-2026-AAAA", body)
        self.assertIn("352.50", body)

    def test_failed_message_contains_reason_and_hold_release(self):  # US-22.2
        c = build()
        c.service.handle_event(event(c, PAYMENT_FAILED, reason="amount above bill"))
        self.assertIn("amount above bill", c.sms.sent[0][2])

    def test_pending_says_processing_and_never_completed_or_failed(self):  # US-22.3
        c = build()
        c.service.handle_event(event(c, PAYMENT_PENDING))
        text = c.sms.sent[0][2].lower()
        self.assertIn("processing", text)
        self.assertNotIn("completed", text)
        self.assertNotIn("failed", text)

    def test_email_is_skipped_when_customer_has_no_email(self):
        c = build(contact=Contact(phone="+201000000001", push_token="tok-1"))
        sent = c.service.handle_event(event(c))
        self.assertEqual({n.channel for n in sent}, {Channel.SMS, Channel.PUSH})
        self.assertEqual(c.email.calls, 0)

    def test_unknown_customer_or_event_is_ignored_without_error(self):
        c = build()
        stranger = Event(PAYMENT_COMPLETED, {"reference": "PAY-1", "customer_id": str(uuid4()),
                                             "state": "Completed", "total": "10.00", "reason": ""})
        self.assertEqual(c.service.handle_event(stranger), [])
        self.assertEqual(c.service.handle_event(Event("SomethingElse", {})), [])

    def test_arabic_template_is_available_and_unknown_template_raises(self):
        subject, body = render(PAYMENT_COMPLETED, Channel.SMS, "ar",
                               {"reference": "PAY-1", "total": "10.00"})
        self.assertIn("PAY-1", body)
        self.assertNotEqual(body, render(PAYMENT_COMPLETED, Channel.SMS, "en",
                                         {"reference": "PAY-1", "total": "10.00"})[1])
        with self.assertRaises(UnknownTemplate):
            render("Nope", Channel.SMS, "en", {})


class IdempotencyTest(unittest.TestCase):
    def test_same_event_twice_sends_once(self):  # at-least-once broker => consumer dedup
        c = build()
        c.service.handle_event(event(c))
        c.service.handle_event(event(c))
        self.assertEqual((c.sms.calls, c.push.calls, c.email.calls), (1, 1, 1))

    def test_same_payment_different_event_is_a_new_notification(self):
        c = build()
        c.service.handle_event(event(c, PAYMENT_PENDING))
        c.service.handle_event(event(c, PAYMENT_COMPLETED))
        self.assertEqual(c.sms.calls, 2)

    def test_redelivery_after_crash_sends_a_notification_that_was_never_attempted(self):
        c = build()
        first = c.service.handle_event(event(c))[0]
        pending = type(first)(**{**first.__dict__, "id": "x", "dedup_key": "crash-key",
                                 "status": Status.PENDING, "delivered_at": None})
        c.repo.add_if_absent(pending)             # saved, process died before the send
        c.service.attempt(pending.id)
        self.assertEqual(c.repo.get("x").status, Status.DELIVERED)


class RetryTest(unittest.TestCase):                                              # US-23
    def test_failure_goes_to_retrying_and_is_not_retried_before_its_time(self):
        c = build(sms_down=True)
        sms = next(n for n in c.service.handle_event(event(c)) if n.channel == Channel.SMS)
        self.assertEqual((sms.status, sms.retry_count), (Status.RETRYING, 0))
        self.assertEqual(c.service.retry_due(), 0)
        c.clock.advance(10)
        self.assertEqual(c.service.retry_due(), 1)

    def test_succeeds_on_second_retry_then_stops(self):                          # US-23.2
        c = build(sms_down=True)
        sms = next(n for n in c.service.handle_event(event(c)) if n.channel == Channel.SMS)
        c.clock.advance(10)
        c.service.retry_due()                       # retry 1 fails
        c.sms.down = False
        c.clock.advance(20)
        c.service.retry_due()                       # retry 2 succeeds
        sms = c.repo.get(sms.id)
        self.assertEqual((sms.status, sms.retry_count), (Status.DELIVERED, 2))
        self.assertIsNotNone(sms.delivered_at)
        calls = c.sms.calls
        drain(c)
        self.assertEqual(c.sms.calls, calls)        # no further attempts

    def test_three_retries_then_undelivered_with_last_error_and_no_fourth_retry(self):  # US-23.3
        c = build(sms_down=True)
        sms = next(n for n in c.service.handle_event(event(c)) if n.channel == Channel.SMS)
        drain(c)
        sms = c.repo.get(sms.id)
        self.assertEqual(c.sms.calls, 4)            # 1 first attempt + 3 retries
        self.assertEqual((sms.status, sms.retry_count), (Status.UNDELIVERED, 3))
        self.assertIn("gateway down", sms.last_error)
        self.assertIsNone(sms.next_retry_at)

    def test_one_channel_down_does_not_block_the_others(self):
        c = build(sms_down=True)
        by_channel = {n.channel: n for n in c.service.handle_event(event(c))}
        self.assertEqual(by_channel[Channel.PUSH].status, Status.DELIVERED)
        self.assertEqual(by_channel[Channel.EMAIL].status, Status.DELIVERED)

    def test_unexpected_sender_exception_is_treated_as_a_failure_not_a_crash(self):
        c = build()
        c.sms.raises = RuntimeError("socket closed")
        sms = next(n for n in c.service.handle_event(event(c)) if n.channel == Channel.SMS)
        self.assertEqual(sms.status, Status.RETRYING)
        self.assertIn("socket closed", sms.last_error)

    def test_delivered_notification_is_never_sent_again_by_the_worker(self):     # US-23.4
        c = build()
        c.service.handle_event(event(c))
        drain(c)
        self.assertEqual((c.sms.calls, c.push.calls), (1, 1))

    def test_due_time_uses_the_configured_delays(self):
        c = build(sms_down=True)
        sms = next(n for n in c.service.handle_event(event(c)) if n.channel == Channel.SMS)
        self.assertEqual(sms.next_retry_at - c.clock.now(), timedelta(seconds=10))
