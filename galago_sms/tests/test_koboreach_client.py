from unittest.mock import Mock, patch

import requests
from odoo.tests.common import TransactionCase

from odoo.addons.galago_sms.tools.koboreach_client import (
    KoboReachApiError,
    KoboReachClient,
    KoboReachConfigurationError,
    KoboReachConnectionError,
)

REQUEST_PATH = "odoo.addons.galago_sms.tools.koboreach_client.requests.request"


def make_response(status, payload):
    response = Mock()
    response.status_code = status
    response.json.return_value = payload
    return response


class TestKoboReachClient(TransactionCase):
    def test_send_message_headers_payload_and_idempotency(self):
        with patch(REQUEST_PATH) as request:
            request.return_value = make_response(
                201, {"id": "msg-1", "delivery_status": "queued", "billing_status": "held"}
            )
            client = KoboReachClient("https://kr.test/api/v1/", "kr_live_prefix.secret")
            result = client.send_message(
                sender_id="ACME",
                to="+2348031234567",
                message="Order confirmed",
                idempotency_key="odoo:abc",
                client_reference="abc",
            )

        self.assertEqual(result["id"], "msg-1")
        args, kwargs = request.call_args
        self.assertEqual(args, ("POST", "https://kr.test/api/v1/messages/"))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer kr_live_prefix.secret")
        self.assertEqual(kwargs["headers"]["Idempotency-Key"], "odoo:abc")
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(
            kwargs["json"],
            {
                "sender_id": "ACME",
                "to": "+2348031234567",
                "message": "Order confirmed",
                "client_reference": "abc",
            },
        )
        self.assertEqual(kwargs["timeout"], client.timeout)

    def test_error_envelope_is_mapped_and_never_contains_api_key(self):
        with patch(REQUEST_PATH) as request:
            request.return_value = make_response(
                402,
                {
                    "error": {
                        "code": "insufficient_credits",
                        "message": "Not enough available SMS credits for this message.",
                    }
                },
            )
            client = KoboReachClient("https://kr.test/api/v1", "kr_live_prefix.secret")
            with self.assertRaises(KoboReachApiError) as caught:
                client.send_message(
                    sender_id="ACME",
                    to="+2348031234567",
                    message="Hi",
                    idempotency_key="key-1",
                )
        self.assertEqual(caught.exception.code, "insufficient_credits")
        self.assertEqual(caught.exception.status_code, 402)
        self.assertFalse(caught.exception.ambiguous)
        self.assertNotIn("kr_live_prefix.secret", str(caught.exception))

    def test_network_failure_on_send_is_ambiguous_but_balance_is_not(self):
        with patch(REQUEST_PATH, side_effect=requests.Timeout("timeout")):
            client = KoboReachClient("https://kr.test/api/v1", "kr_live_prefix.secret")
            with self.assertRaises(KoboReachConnectionError) as send_error:
                client.send_message(
                    sender_id="ACME",
                    to="+2348031234567",
                    message="Hi",
                    idempotency_key="key-1",
                )
            self.assertTrue(send_error.exception.ambiguous)
            self.assertNotIn("kr_live_prefix.secret", str(send_error.exception))
            with self.assertRaises(KoboReachConnectionError) as balance_error:
                client.get_balance()
            self.assertFalse(balance_error.exception.ambiguous)

    def test_server_error_on_send_is_marked_ambiguous(self):
        with patch(REQUEST_PATH) as request:
            request.return_value = make_response(
                503, {"error": {"code": "service_unavailable", "message": "Try later"}}
            )
            client = KoboReachClient("https://kr.test/api/v1", "kr_live_prefix.secret")
            with self.assertRaises(KoboReachApiError) as caught:
                client.send_message(
                    sender_id="ACME",
                    to="+2348031234567",
                    message="Hi",
                    idempotency_key="key-1",
                )
        self.assertTrue(caught.exception.ambiguous)
        self.assertEqual(caught.exception.status_code, 503)

    def test_configuration_validation(self):
        for base_url, api_key in (("", "key"), ("https://kr.test", ""), ("ftp://kr.test", "key")):
            with self.assertRaises(KoboReachConfigurationError):
                KoboReachClient(base_url, api_key)
