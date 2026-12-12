import json
import unittest

import httpx

from notifications.adapters.http_sender import HttpGatewaySender
from notifications.domain.models import Channel
from notifications.domain.ports import DeliveryError


def sender(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return HttpGatewaySender(Channel.SMS, "https://sms.example/send", api_key="secret",
                             timeout=2.0, client=client)


class HttpSenderTest(unittest.TestCase):
    def test_posts_json_with_bearer_key_and_accepts_2xx(self):
        seen = {}

        def handler(request):
            seen.update(body=json.loads(request.content), auth=request.headers["authorization"])
            return httpx.Response(202)

        sender(handler).send("+201000000001", "", "hello")
        self.assertEqual(seen, {"body": {"to": "+201000000001", "subject": "", "message": "hello"},
                                "auth": "Bearer secret"})

    def test_server_error_client_error_and_timeout_all_become_delivery_errors(self):
        for handler in (lambda r: httpx.Response(503), lambda r: httpx.Response(400)):
            with self.assertRaises(DeliveryError):
                sender(handler).send("+20100", "", "x")

        def timeout(request):
            raise httpx.ConnectTimeout("slow", request=request)

        with self.assertRaises(DeliveryError):
            sender(timeout).send("+20100", "", "x")
