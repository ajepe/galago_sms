"""Odoo SMS provider adapter for Kestrel."""

from __future__ import annotations

import logging

from odoo import _
from odoo.addons.sms.tools.sms_api import SmsApiBase

from .kestrel_client import (
    KestrelApiError,
    KestrelConfigurationError,
    KestrelConnectionError,
    KestrelError,
)

_logger = logging.getLogger(__name__)


class SmsApiKestrel(SmsApiBase):
    """Send Odoo SMS batches through the Kestrel tenant API."""

    PROVIDER_TO_SMS_FAILURE_TYPE = SmsApiBase.PROVIDER_TO_SMS_FAILURE_TYPE | {
        "insufficient_credit": "sms_credit",
    }

    def _get_sms_api_error_messages(self):
        errors = super()._get_sms_api_error_messages()
        errors.update(
            {
                "insufficient_credit": _(
                    "Your Kestrel wallet does not have enough credits. Top up in the Kestrel portal."
                ),
                "wrong_number_format": _(
                    "The phone number is not a valid Nigerian mobile number."
                ),
                "sms_number_missing": _("The recipient phone number is missing."),
                "kestrel_sender_missing": _(
                    "No default sender ID is configured. Sync approved senders and choose one "
                    "in Kestrel settings."
                ),
                "kestrel_sender_unavailable": _(
                    "The selected sender ID is not approved for this Kestrel account."
                ),
                "kestrel_ambiguous": _(
                    "Kestrel did not confirm whether the SMS was accepted. Check the "
                    "Kestrel portal before resending; it was not retried automatically."
                ),
                "kestrel_not_configured": _(
                    "Kestrel is not configured. Enter the API base URL and API key in settings."
                ),
                "kestrel_error": _("Kestrel rejected the SMS."),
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

        sender = company.kestrel_default_sender_id
        if not sender or not sender.active or sender.company_id != company:
            return {
                "uuid": uuid,
                "state": "kestrel_sender_missing",
                "failure_reason": str(
                    self._get_sms_api_error_messages()["kestrel_sender_missing"]
                ),
            }

        try:
            client = company._kestrel_client()
        except KestrelConfigurationError as exc:
            return {
                "uuid": uuid,
                "state": "kestrel_not_configured",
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
        except KestrelApiError as exc:
            return self._api_error_result(company, uuid, exc)
        except KestrelConnectionError as exc:
            if exc.ambiguous:
                return {
                    "uuid": uuid,
                    "state": "kestrel_ambiguous",
                    "failure_reason": str(
                        self._get_sms_api_error_messages()["kestrel_ambiguous"]
                    ),
                }
            return {
                "uuid": uuid,
                "state": "kestrel_unavailable",
                "failure_reason": "Could not reach Kestrel. Check the API URL and network connection.",
            }
        except KestrelConfigurationError as exc:
            return {
                "uuid": uuid,
                "state": "kestrel_not_configured",
                "failure_reason": exc.message,
            }
        except KestrelError as exc:
            _logger.warning("Kestrel SMS error for uuid=%s code=%s", uuid, exc.code)
            return {
                "uuid": uuid,
                "state": "kestrel_error",
                "failure_reason": exc.message,
            }
        except Exception:  # pragma: no cover - defensive provider boundary
            _logger.exception("Unexpected Kestrel error for SMS uuid=%s", uuid)
            return {
                "uuid": uuid,
                "state": "kestrel_ambiguous",
                "failure_reason": str(
                    self._get_sms_api_error_messages()["kestrel_ambiguous"]
                ),
            }

        return {
            "uuid": uuid,
            "state": "success",
            "failure_reason": False,
            "kestrel_message_id": response.get("id"),
        }

    def _api_error_result(self, company, uuid, exc):
        messages = self._get_sms_api_error_messages()
        if exc.ambiguous:
            return {
                "uuid": uuid,
                "state": "kestrel_ambiguous",
                "failure_reason": str(messages["kestrel_ambiguous"]),
            }
        if exc.code == "insufficient_credits":
            topup_url = company._kestrel_topup_url()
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
                "state": "kestrel_sender_unavailable",
                "failure_reason": "%s %s"
                % (exc.message, str(messages["kestrel_sender_unavailable"])),
            }
        if exc.code == "configuration_error":
            return {
                "uuid": uuid,
                "state": "kestrel_not_configured",
                "failure_reason": exc.message,
            }
        _logger.warning(
            "Kestrel rejected SMS uuid=%s code=%s status=%s",
            uuid,
            exc.code,
            exc.status_code,
        )
        return {
            "uuid": uuid,
            "state": "kestrel_error",
            "failure_reason": exc.message,
        }
