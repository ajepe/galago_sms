"""Odoo SMS provider adapter for KoboReach."""

from __future__ import annotations

import logging

from odoo import _
from odoo.addons.sms.tools.sms_api import SmsApiBase

from .koboreach_client import (
    KoboReachApiError,
    KoboReachConfigurationError,
    KoboReachConnectionError,
    KoboReachError,
)

_logger = logging.getLogger(__name__)


class SmsApiKoboReach(SmsApiBase):
    """Send Odoo SMS batches through the KoboReach tenant API."""

    PROVIDER_TO_SMS_FAILURE_TYPE = SmsApiBase.PROVIDER_TO_SMS_FAILURE_TYPE | {
        "insufficient_credit": "sms_credit",
    }

    def _get_sms_api_error_messages(self):
        errors = super()._get_sms_api_error_messages()
        errors.update(
            {
                "insufficient_credit": _(
                    "Your KoboReach wallet does not have enough credits. Top up in the KoboReach portal."
                ),
                "wrong_number_format": _(
                    "The phone number is not a valid Nigerian mobile number."
                ),
                "sms_number_missing": _("The recipient phone number is missing."),
                "koboreach_sender_missing": _(
                    "No default sender ID is configured. Sync approved senders and choose one "
                    "in KoboReach settings."
                ),
                "koboreach_sender_unavailable": _(
                    "The selected sender ID is not approved for this KoboReach account."
                ),
                "koboreach_ambiguous": _(
                    "KoboReach did not confirm whether the SMS was accepted. Check the "
                    "KoboReach portal before resending; it was not retried automatically."
                ),
                "koboreach_not_configured": _(
                    "KoboReach is not configured. Enter the API base URL and API key in settings."
                ),
                "koboreach_error": _("KoboReach rejected the SMS."),
            }
        )
        return errors

    def _send_sms_batch(self, messages, delivery_reports_url=False):
        """Return one Odoo result dict per SMS number, never raising for provider errors."""
        company = (self.company or self.env.company).sudo()
        results = []
        for message in messages:
            body = message.get("content") or ""
            for number_info in message.get("numbers") or []:
                results.append(
                    self._send_one(
                        company,
                        uuid=number_info.get("uuid"),
                        to=number_info.get("number") or "",
                        body=body,
                    )
                )
        return results

    def _send_one(self, company, *, uuid, to, body):
        if not (to or "").strip():
            return {
                "uuid": uuid,
                "state": "sms_number_missing",
                "failure_reason": str(self._get_sms_api_error_messages()["sms_number_missing"]),
            }

        sender = company.koboreach_default_sender_id
        if not sender or not sender.active or sender.company_id != company:
            return {
                "uuid": uuid,
                "state": "koboreach_sender_missing",
                "failure_reason": str(
                    self._get_sms_api_error_messages()["koboreach_sender_missing"]
                ),
            }

        try:
            client = company._koboreach_client()
        except KoboReachConfigurationError as exc:
            return {
                "uuid": uuid,
                "state": "koboreach_not_configured",
                "failure_reason": exc.message,
            }

        try:
            response = client.send_message(
                sender_id=sender.name,
                to=to,
                message=body,
                idempotency_key="odoo:%s" % uuid,
                client_reference=uuid,
            )
        except KoboReachApiError as exc:
            return self._api_error_result(company, uuid, exc)
        except KoboReachConnectionError as exc:
            if exc.ambiguous:
                return {
                    "uuid": uuid,
                    "state": "koboreach_ambiguous",
                    "failure_reason": str(
                        self._get_sms_api_error_messages()["koboreach_ambiguous"]
                    ),
                }
            return {
                "uuid": uuid,
                "state": "koboreach_unavailable",
                "failure_reason": "Could not reach KoboReach. Check the API URL and network connection.",
            }
        except KoboReachConfigurationError as exc:
            return {
                "uuid": uuid,
                "state": "koboreach_not_configured",
                "failure_reason": exc.message,
            }
        except KoboReachError as exc:
            _logger.warning("KoboReach SMS error for uuid=%s code=%s", uuid, exc.code)
            return {
                "uuid": uuid,
                "state": "koboreach_error",
                "failure_reason": exc.message,
            }
        except Exception:  # pragma: no cover - defensive provider boundary
            _logger.exception("Unexpected KoboReach error for SMS uuid=%s", uuid)
            return {
                "uuid": uuid,
                "state": "koboreach_ambiguous",
                "failure_reason": str(
                    self._get_sms_api_error_messages()["koboreach_ambiguous"]
                ),
            }

        return {
            "uuid": uuid,
            "state": "success",
            "failure_reason": False,
            "koboreach_message_id": response.get("id"),
        }

    def _api_error_result(self, company, uuid, exc):
        messages = self._get_sms_api_error_messages()
        if exc.ambiguous:
            return {
                "uuid": uuid,
                "state": "koboreach_ambiguous",
                "failure_reason": str(messages["koboreach_ambiguous"]),
            }
        if exc.code == "insufficient_credits":
            topup_url = company._koboreach_topup_url()
            reason = exc.message
            if topup_url:
                reason = "%s Top up: %s" % (reason, topup_url)
            return {
                "uuid": uuid,
                "state": "insufficient_credit",
                "failure_reason": reason,
            }
        if exc.code == "invalid_phone_number":
            return {
                "uuid": uuid,
                "state": "wrong_number_format",
                "failure_reason": exc.message,
            }
        if exc.code == "sender_not_available":
            return {
                "uuid": uuid,
                "state": "koboreach_sender_unavailable",
                "failure_reason": "%s %s"
                % (exc.message, str(messages["koboreach_sender_unavailable"])),
            }
        if exc.code == "configuration_error":
            return {
                "uuid": uuid,
                "state": "koboreach_not_configured",
                "failure_reason": exc.message,
            }
        _logger.warning(
            "KoboReach rejected SMS uuid=%s code=%s status=%s",
            uuid,
            exc.code,
            exc.status_code,
        )
        return {
            "uuid": uuid,
            "state": "koboreach_error",
            "failure_reason": exc.message,
        }
