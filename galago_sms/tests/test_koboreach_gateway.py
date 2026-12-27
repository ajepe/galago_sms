from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.galago_sms.tools.koboreach_client import (
    KoboReachApiError,
    KoboReachClient,
    KoboReachConfigurationError,
    KoboReachConnectionError,
)


@tagged("post_install", "-at_install", "koboreach")
class TestKoboReachGateway(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.sudo().write(
            {
                "sms_provider": "koboreach",
                "koboreach_api_base_url": "http://koboreach.test/api/v1",
                "koboreach_api_key": "kr_live_testkey.secret",
                "koboreach_default_sender_id": False,
                "koboreach_low_balance_threshold": 50,
                "koboreach_low_balance_email": "ops@koboreach.test",
            }
        )

    def _sync_senders(self, values=("ACME",)):
        results = [
            {"id": "sender-%s" % value.lower(), "value": value, "status": "approved"}
            for value in values
        ]
        with patch.object(
            KoboReachClient, "list_senders", return_value={"results": results}
        ):
            senders = self.company.sudo()._koboreach_sync_senders()
        return senders.with_env(self.env)

    def _setup_default_sender(self, value="ACME"):
        sender = self._sync_senders((value,))
        self.company.sudo().koboreach_default_sender_id = sender[0]
        return sender[0]

    # ------------------------------------------------------------------
    # Settings, sender sync, connection test and dashboard
    # ------------------------------------------------------------------

    def test_company_is_configured_for_koboreach_provider(self):
        self.assertEqual(self.company.sms_provider, "koboreach")
        self.assertIsNotNone(self.company._koboreach_client())
        self.assertEqual(
            self.company._koboreach_portal_base_url(), "http://koboreach.test"
        )
        self.assertEqual(
            self.company._koboreach_topup_url(), "http://koboreach.test/portal/billing/"
        )
        self.assertEqual(self.company._get_sms_api_class().__name__, "SmsApiKoboReach")
        sms = self.env["sms.sms"].create({"body": "Hello", "number": "+2348031234567"})
        self.assertEqual(sms.record_company_id, self.company)

    def test_sender_sync_archives_stale_senders_and_clears_default(self):
        senders = self._sync_senders(("ACME", "SECOND"))
        self.assertEqual(set(senders.mapped("name")), {"ACME", "SECOND"})
        self.assertTrue(all(senders.mapped("active")))
        acme = senders.filtered(lambda sender: sender.name == "ACME")
        self.company.sudo().koboreach_default_sender_id = acme
        self.assertEqual(self.company.koboreach_default_sender_id, acme)

        remaining = self._sync_senders(("SECOND",))
        self.assertEqual(remaining.mapped("name"), ["SECOND"])
        acme.invalidate_recordset()
        self.assertFalse(acme.active)
        self.assertFalse(self.company.koboreach_default_sender_id)

    def test_default_sender_must_belong_to_same_company(self):
        other_company = self.env["res.company"].sudo().create(
            {"name": "Other KoboReach Company", "sms_provider": "koboreach"}
        )
        other_sender = self.env["koboreach.sender"].sudo().create(
            {
                "name": "OTHER",
                "remote_id": "other-remote",
                "company_id": other_company.id,
            }
        )
        with self.assertRaises(ValidationError):
            self.company.sudo().koboreach_default_sender_id = other_sender

        sender = self._setup_default_sender("ACME")
        with self.assertRaises(ValidationError):
            other_company.sudo().koboreach_default_sender_id = sender

    def test_settings_action_tests_connection_and_syncs_senders(self):
        balance = {"available": 120, "held": 3, "total": 123, "price_version": "standard-v1"}
        senders = {"results": [{"id": "s1", "value": "ACME", "status": "approved"}]}
        settings_record = self.env["res.config.settings"].create(
            {"company_id": self.company.id}
        )
        with (
            patch.object(KoboReachClient, "get_balance", return_value=balance),
            patch.object(KoboReachClient, "list_senders", return_value=senders),
        ):
            action = settings_record.action_koboreach_test_connection()
        self.assertEqual(action["type"], "ir.actions.client")
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(action["params"]["type"], "success")
        self.assertIn("120", action["params"]["message"])
        self.assertIn("3", action["params"]["message"])
        self.assertEqual(self.company.koboreach_sender_ids.mapped("name"), ["ACME"])

        self.company.sudo().koboreach_api_key = False
        with self.assertRaises(UserError):
            settings_record.action_koboreach_test_connection()

    def test_dashboard_defaults_refresh_and_topup_link(self):
        balance = {"available": 80, "held": 2, "total": 82}
        senders = {
            "results": [
                {"id": "s1", "value": "ACME", "status": "approved"},
                {"id": "s2", "value": "ACMEOPS", "status": "approved"},
            ]
        }
        Dashboard = self.env["koboreach.dashboard"]
        with (
            patch.object(KoboReachClient, "get_balance", return_value=balance),
            patch.object(KoboReachClient, "list_senders", return_value=senders),
        ):
            defaults = Dashboard.default_get(
                ["available_credits", "approved_senders", "topup_url", "status_message"]
            )
        self.assertEqual(defaults["available_credits"], 80)
        self.assertEqual(defaults["held_credits"], 2)
        self.assertIn("ACME", defaults["approved_senders"])
        self.assertIn("ACMEOPS", defaults["approved_senders"])
        self.assertEqual(defaults["topup_url"], "http://koboreach.test/portal/billing/")

        dashboard = Dashboard.create(
            {
                "company_id": self.company.id,
                "available_credits": 80,
                "held_credits": 2,
                "topup_url": "http://koboreach.test/portal/billing/",
            }
        )
        topup = dashboard.action_open_topup()
        self.assertEqual(topup["type"], "ir.actions.act_url")
        self.assertEqual(topup["url"], "http://koboreach.test/portal/billing/")

        with (
            patch.object(
                KoboReachClient, "get_balance", return_value={"available": 55, "held": 0}
            ),
            patch.object(KoboReachClient, "list_senders", return_value={"results": []}),
        ):
            reload_action = dashboard.action_refresh()
        self.assertEqual(dashboard.available_credits, 55)
        self.assertEqual(reload_action["res_model"], "koboreach.dashboard")

        with patch.object(
            KoboReachClient,
            "get_balance",
            side_effect=KoboReachApiError("Invalid API key.", code="invalid_api_key", status_code=401),
        ):
            reload_action = dashboard.action_refresh()
        self.assertIn("Invalid API key", dashboard.status_message)
        self.assertEqual(reload_action["res_model"], "koboreach.dashboard")

    def test_settings_and_dashboard_views_load(self):
        settings_view = self.env["res.config.settings"].get_view(view_type="form")
        self.assertIn("action_koboreach_test_connection", settings_view["arch"])
        dashboard_view = self.env["koboreach.dashboard"].get_view(view_type="form")
        self.assertIn("action_open_topup", dashboard_view["arch"])
        sms_view = self.env["sms.sms"].get_view(view_type="form")
        self.assertIn("koboreach_message_id", sms_view["arch"])

    # ------------------------------------------------------------------
    # Sending via standard Odoo SMS flow + idempotency + error mapping
    # ------------------------------------------------------------------

    def test_send_sms_success_is_idempotent_and_not_resent(self):
        sender = self._setup_default_sender("ACME")
        sms = self.env["sms.sms"].create(
            {"body": "Your order has been confirmed.", "number": "+2348031234567"}
        )
        with patch.object(
            KoboReachClient,
            "send_message",
            return_value={"id": "11111111-1111-1111-1111-111111111111"},
        ) as send_mock:
            sms.send(unlink_sent=False)
            send_mock.assert_called_once_with(
                sender_id="ACME",
                to="+2348031234567",
                message="Your order has been confirmed.",
                idempotency_key="odoo:%s" % sms.uuid,
                client_reference=sms.uuid,
            )
            sms.invalidate_recordset()
            self.assertEqual(sms.state, "pending")
            self.assertFalse(sms.failure_type)
            self.assertEqual(
                sms.koboreach_message_id, "11111111-1111-1111-1111-111111111111"
            )
            self.assertFalse(sms.koboreach_last_error)
            self.assertEqual(sms.record_company_id, self.company)

            # Sending again is a no-op: no second API call for an already-sent record.
            sms.send(unlink_sent=False)
            self.assertEqual(send_mock.call_count, 1)

    def test_send_via_partner_message_creates_tracker_and_notification(self):
        self._setup_default_sender("ACME")
        partner = self.env["res.partner"].create(
            {"name": "Kobo Customer", "phone": "+2348031234567"}
        )
        with patch.object(
            KoboReachClient,
            "send_message",
            return_value={"id": "22222222-2222-2222-2222-222222222222"},
        ):
            partner._message_sms(
                body="Your order has shipped.", partner_ids=[partner.id]
            )
        sms = self.env["sms.sms"].search(
            [("body", "=", "Your order has shipped.")], limit=1
        )
        self.assertTrue(sms)
        self.assertEqual(sms.state, "pending")
        self.assertEqual(sms.koboreach_message_id, "22222222-2222-2222-2222-222222222222")
        tracker = sms.sms_tracker_id
        self.assertTrue(tracker)
        self.assertEqual(
            tracker.koboreach_message_id, "22222222-2222-2222-2222-222222222222"
        )
        self.assertEqual(tracker.mail_notification_id.notification_status, "pending")

    def test_sms_composer_numbers_sends_through_koboreach(self):
        self._setup_default_sender("ACME")
        composer = self.env["sms.composer"].create(
            {
                "body": "Composer message from Odoo",
                "composition_mode": "numbers",
                "numbers": "+2348031234567",
            }
        )
        with patch.object(
            KoboReachClient,
            "send_message",
            return_value={"id": "composer-message-1"},
        ) as send_mock:
            composer._action_send_sms()
            self.assertEqual(send_mock.call_count, 1)
        sms = self.env["sms.sms"].search(
            [("body", "=", "Composer message from Odoo")], limit=1
        )
        self.assertTrue(sms)
        sms.invalidate_recordset()
        self.assertEqual(sms.state, "pending")
        self.assertEqual(sms.koboreach_message_id, "composer-message-1")
        self.assertEqual(
            send_mock.call_args.kwargs["idempotency_key"], "odoo:%s" % sms.uuid
        )
        self.assertEqual(send_mock.call_args.kwargs["message"], "Composer message from Odoo")

    def test_error_mapping_for_credit_phone_sender_and_ambiguous_errors(self):
        self._setup_default_sender("ACME")
        cases = [
            (
                KoboReachApiError(
                    "Not enough available SMS credits for this message.",
                    code="insufficient_credits",
                    status_code=402,
                ),
                "sms_credit",
                "Top up: http://koboreach.test/portal/billing/",
            ),
            (
                KoboReachApiError(
                    "Enter a valid Nigerian mobile number.",
                    code="invalid_phone_number",
                    status_code=422,
                ),
                "sms_number_format",
                "valid Nigerian mobile number",
            ),
            (
                KoboReachApiError(
                    "The sender ID is not approved for this account.",
                    code="sender_not_available",
                    status_code=403,
                ),
                "unknown",
                "not approved",
            ),
            (
                KoboReachConnectionError("Could not reach KoboReach.", ambiguous=True),
                "unknown",
                "not retried automatically",
            ),
        ]
        for index, (error, expected_failure_type, expected_text) in enumerate(cases):
            with self.subTest(code=error.code):
                sms = self.env["sms.sms"].create(
                    {"body": "Error test %s" % index, "number": "+2348031234567"}
                )
                with patch.object(KoboReachClient, "send_message", side_effect=error) as send_mock:
                    sms.send(unlink_sent=False)
                    self.assertEqual(send_mock.call_count, 1)
                sms.invalidate_recordset()
                self.assertEqual(sms.state, "error")
                self.assertEqual(sms.failure_type, expected_failure_type)
                self.assertIn(expected_text, sms.koboreach_last_error)
                self.assertFalse(sms.koboreach_message_id)
                if expected_failure_type == "unknown":
                    # No automatic resend loop: Odoo's cron only picks outgoing records.
                    sms.send(unlink_sent=False)
                    self.assertEqual(send_mock.call_count, 1)

    def test_insufficient_credit_notification_carries_topup_message(self):
        self._setup_default_sender("ACME")
        partner = self.env["res.partner"].create(
            {"name": "No Credit Customer", "phone": "+2348031234567"}
        )
        error = KoboReachApiError(
            "Not enough available SMS credits for this message.",
            code="insufficient_credits",
            status_code=402,
        )
        with patch.object(KoboReachClient, "send_message", side_effect=error):
            partner._message_sms(
                body="Receipt for your payment", partner_ids=[partner.id]
            )
        sms = self.env["sms.sms"].search(
            [("body", "=", "Receipt for your payment")], limit=1
        )
        tracker = sms.sms_tracker_id
        notification = tracker.mail_notification_id
        self.assertEqual(sms.state, "error")
        self.assertEqual(sms.failure_type, "sms_credit")
        self.assertEqual(notification.notification_status, "exception")
        self.assertEqual(notification.failure_type, "sms_credit")
        self.assertIn("Top up: http://koboreach.test/portal/billing/", notification.failure_reason)

    def test_missing_sender_and_missing_configuration_do_not_call_api(self):
        sms = self.env["sms.sms"].create(
            {"body": "No sender", "number": "+2348031234567"}
        )
        with patch.object(KoboReachClient, "send_message") as send_mock:
            sms.send(unlink_sent=False)
            send_mock.assert_not_called()
        sms.invalidate_recordset()
        self.assertEqual(sms.state, "error")
        self.assertIn("No default sender ID", sms.koboreach_last_error)

        self._setup_default_sender("ACME")
        self.company.sudo().koboreach_api_key = False
        sms2 = self.env["sms.sms"].create(
            {"body": "No config", "number": "+2348031234567"}
        )
        with patch.object(KoboReachClient, "send_message") as send_mock:
            sms2.send(unlink_sent=False)
            send_mock.assert_not_called()
        sms2.invalidate_recordset()
        self.assertEqual(sms2.state, "error")
        self.assertIn("not configured", sms2.koboreach_last_error.lower())

    def test_missing_phone_number_is_rejected_locally(self):
        self._setup_default_sender("ACME")
        sms = self.env["sms.sms"].create({"body": "No number", "number": False})
        with patch.object(KoboReachClient, "send_message") as send_mock:
            sms.send(unlink_sent=False)
            send_mock.assert_not_called()
        sms.invalidate_recordset()
        self.assertEqual(sms.state, "error")
        self.assertEqual(sms.failure_type, "sms_number_missing")

    # ------------------------------------------------------------------
    # Delivery polling
    # ------------------------------------------------------------------

    def test_polling_updates_delivery_states_and_cursor(self):
        self._setup_default_sender("ACME")
        partner_delivered = self.env["res.partner"].create(
            {"name": "Delivered Customer", "phone": "+2348031234567"}
        )
        partner_failed = self.env["res.partner"].create(
            {"name": "Failed Customer", "phone": "+2348031234568"}
        )
        with patch.object(
            KoboReachClient,
            "send_message",
            side_effect=[{"id": "msg-delivered"}, {"id": "msg-failed"}],
        ):
            partner_delivered._message_sms(
                body="Delivered message", partner_ids=[partner_delivered.id]
            )
            partner_failed._message_sms(
                body="Failed message", partner_ids=[partner_failed.id]
            )
        sms_delivered = self.env["sms.sms"].search(
            [("koboreach_message_id", "=", "msg-delivered")], limit=1
        )
        sms_failed = self.env["sms.sms"].search(
            [("koboreach_message_id", "=", "msg-failed")], limit=1
        )
        self.assertTrue(sms_delivered and sms_failed)
        tracker_delivered = sms_delivered.sms_tracker_id
        tracker_failed = sms_failed.sms_tracker_id

        first_response = {
            "server_time": "2026-12-19T12:00:00+00:00",
            "results": [
                {"id": "msg-delivered", "delivery_status": "delivered"},
                {
                    "id": "msg-failed",
                    "delivery_status": "failed",
                    "error": {"code": "provider_failed", "message": "Network rejected the message."},
                },
            ],
        }
        with patch.object(
            KoboReachClient, "list_messages", return_value=first_response
        ) as list_mock:
            updated = self.company.sudo()._koboreach_poll_delivery_statuses(batch_limit=50)
            list_mock.assert_called_once_with(since=None, limit=50)

        self.assertEqual(updated, 2)
        sms_delivered.invalidate_recordset()
        sms_failed.invalidate_recordset()
        self.assertEqual(sms_delivered.state, "sent")
        self.assertEqual(tracker_delivered.mail_notification_id.notification_status, "sent")
        self.assertEqual(sms_failed.state, "error")
        self.assertIn("Network rejected the message.", sms_failed.koboreach_last_error)
        self.assertEqual(tracker_failed.mail_notification_id.notification_status, "exception")
        self.assertEqual(tracker_failed.mail_notification_id.failure_type, "sms_not_delivered")
        self.assertIn(
            "Network rejected the message.", tracker_failed.mail_notification_id.failure_reason
        )
        self.assertEqual(
            self.company.koboreach_poll_cursor, "2026-12-19T12:00:00+00:00"
        )

        # Next poll starts from cursor; a late failure must not downgrade a delivered SMS.
        second_response = {
            "server_time": "2026-12-19T12:05:00+00:00",
            "results": [
                {
                    "id": "msg-delivered",
                    "delivery_status": "failed",
                    "error": {"message": "Late contradictory failure"},
                }
            ],
        }
        with patch.object(
            KoboReachClient, "list_messages", return_value=second_response
        ) as list_mock:
            self.company.sudo()._koboreach_poll_delivery_statuses(batch_limit=50)
            list_mock.assert_called_once_with(
                since="2026-12-19T12:00:00+00:00", limit=50
            )
        sms_delivered.invalidate_recordset()
        self.assertEqual(sms_delivered.state, "sent")
        self.assertEqual(tracker_delivered.mail_notification_id.notification_status, "sent")
        self.assertEqual(
            self.company.koboreach_poll_cursor, "2026-12-19T12:05:00+00:00"
        )

    def test_cron_entrypoint_polls_configured_companies(self):
        response = {"server_time": "2026-12-19T13:00:00+00:00", "results": []}
        with patch.object(KoboReachClient, "list_messages", return_value=response) as list_mock:
            self.env["sms.sms"]._koboreach_poll_delivery_statuses()
        self.assertEqual(list_mock.call_count, 1)
        self.assertEqual(
            self.company.koboreach_poll_cursor, "2026-12-19T13:00:00+00:00"
        )

    # ------------------------------------------------------------------
    # Low-balance alerts
    # ------------------------------------------------------------------

    def _low_balance_mails(self):
        return self.env["mail.mail"].sudo().search(
            [("subject", "ilike", "KoboReach low SMS balance")]
        )

    def test_low_balance_alert_fires_once_and_resets_after_recovery(self):
        self.company.sudo().koboreach_low_balance_threshold = 50
        self.company.sudo().koboreach_low_balance_alerted_at = False
        with patch.object(
            KoboReachClient,
            "get_balance",
            return_value={"available": 20, "held": 5, "total": 25},
        ):
            self.assertTrue(self.company.sudo()._koboreach_check_low_balance())
        mails = self._low_balance_mails()
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails[0].email_to, "ops@koboreach.test")
        self.assertIn("20", mails[0].subject)
        self.assertIn("http://koboreach.test/portal/billing/", mails[0].body_html)
        self.assertTrue(self.company.koboreach_low_balance_alerted_at)

        with patch.object(
            KoboReachClient,
            "get_balance",
            return_value={"available": 15, "held": 5, "total": 20},
        ):
            self.assertFalse(self.company.sudo()._koboreach_check_low_balance())
        self.assertEqual(len(self._low_balance_mails()), 1)

        # Recovery above threshold resets the latch silently.
        with patch.object(
            KoboReachClient,
            "get_balance",
            return_value={"available": 120, "held": 0, "total": 120},
        ):
            self.assertFalse(self.company.sudo()._koboreach_check_low_balance())
        self.assertFalse(self.company.koboreach_low_balance_alerted_at)
        self.assertEqual(len(self._low_balance_mails()), 1)

        # A new dip triggers a new alert.
        with patch.object(
            KoboReachClient,
            "get_balance",
            return_value={"available": 10, "held": 0, "total": 10},
        ):
            self.assertTrue(self.company.sudo()._koboreach_check_low_balance())
        self.assertEqual(len(self._low_balance_mails()), 2)

    def test_low_balance_alert_can_be_disabled_and_cron_wrapper_counts_alerts(self):
        self.company.sudo().koboreach_low_balance_threshold = 0
        with patch.object(KoboReachClient, "get_balance") as balance_mock:
            self.assertFalse(self.company.sudo()._koboreach_check_low_balance())
            balance_mock.assert_not_called()

        self.company.sudo().koboreach_low_balance_threshold = 50
        self.company.sudo().koboreach_low_balance_alerted_at = False
        with patch.object(
            KoboReachClient,
            "get_balance",
            return_value={"available": 20, "held": 0, "total": 20},
        ):
            alerted = self.env["res.company"]._koboreach_check_all_low_balances()
        self.assertEqual(alerted, 1)
        with patch.object(
            KoboReachClient,
            "get_balance",
            side_effect=KoboReachConfigurationError("bad config"),
        ):
            # Errors are logged and do not crash the cron.
            self.env["res.company"]._koboreach_check_all_low_balances()
