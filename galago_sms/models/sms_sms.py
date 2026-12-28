from __future__ import annotations

import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class SmsSms(models.Model):
    _inherit = "sms.sms"

    record_company_id = fields.Many2one(
        "res.company",
        string="Company",
        ondelete="set null",
        index=True,
    )
    kestrel_message_id = fields.Char(
        string="Kestrel message ID",
        readonly=True,
        copy=False,
        index=True,
    )
    kestrel_last_error = fields.Char(
        string="Kestrel last error",
        readonly=True,
        copy=False,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals["record_company_id"] = vals.get("record_company_id") or self.env.company.id
        return super().create(vals_list)

    def _get_sms_company(self):
        return (
            self.mail_message_id.record_company_id
            or self.record_company_id
            or super()._get_sms_company()
        )

    def _split_by_api(self):
        """Route companies configured for Kestrel to SmsApiKestrel."""
        sms_by_company = self.grouped(lambda sms: sms._get_sms_company())
        todo_via_super = self.browse()
        for company, company_sms in sms_by_company.items():
            if company.sms_provider == "kestrel":
                sms_api = company._get_sms_api_class()(self.env)
                sms_api._set_company(company)
                yield sms_api, company_sms
            else:
                todo_via_super |= company_sms
        if todo_via_super:
            yield from super()._split_by_api()

    def _handle_call_result_hook(self, results):
        results = list(results or [])
        odoo_sms = self.filtered(lambda sms: sms._get_sms_company().sms_provider == "kestrel")
        by_uuid = {sms.uuid: sms for sms in odoo_sms}
        for result in results:
            sms = by_uuid.get(result.get("uuid"))
            if not sms:
                continue
            vals = {}
            message_id = result.get("kestrel_message_id")
            if message_id:
                vals["kestrel_message_id"] = message_id
                if sms.sms_tracker_id:
                    sms.sms_tracker_id.kestrel_message_id = message_id
            if result.get("state") == "success":
                vals["kestrel_last_error"] = False
            else:
                vals["kestrel_last_error"] = (result.get("failure_reason") or "")[:500]
            if vals:
                sms.write(vals)

        other_sms = self - odoo_sms
        if other_sms:
            other_uuids = set(other_sms.mapped("uuid"))
            super(SmsSms, other_sms)._handle_call_result_hook(
                [result for result in results if result.get("uuid") in other_uuids]
            )

    @api.model
    def _kestrel_apply_delivery_row(self, row):
        """Apply one Kestrel message row to matching Odoo SMS/tracker records."""
        message_id = row.get("id")
        delivery_status = row.get("delivery_status")
        if not message_id:
            return 0
        Sms = self.sudo()
        sms = Sms.search([("kestrel_message_id", "=", message_id)], limit=1)
        trackers = self.env["sms.tracker"].sudo().search(
            [("kestrel_message_id", "=", message_id)]
        )
        if not sms and not trackers:
            return 0

        error = row.get("error") if isinstance(row.get("error"), dict) else {}
        error_message = (error.get("message") or "").strip()
        error_code = (error.get("code") or "").strip()

        if delivery_status == "delivered":
            if sms:
                if sms.state != "sent":
                    sms._update_sms_state_and_trackers("sent")
                else:
                    sms.kestrel_last_error = False
            for tracker in trackers:
                if tracker.mail_notification_id.notification_status != "sent":
                    tracker._action_update_from_sms_state("sent")
            return 1

        if delivery_status in ("failed", "rejected"):
            # Never downgrade an SMS already marked delivered.
            delivered = (sms and sms.state == "sent") or any(
                tracker.mail_notification_id.notification_status == "sent"
                for tracker in trackers
            )
            if delivered:
                return 0
            is_rejected = delivery_status == "rejected"
            provider_error = "rejected" if is_rejected else "not_delivered"
            reason = (
                error_message
                or (
                    "Kestrel rejected the message."
                    if is_rejected
                    else "Kestrel could not deliver the message."
                )
            )
            if error_code:
                reason = "%s (%s)" % (reason, error_code)
            for tracker in trackers:
                tracker._action_update_from_provider_error(
                    provider_error, failure_reason=reason[:500]
                )
            if sms and sms.state not in ("sent", "canceled"):
                sms.write(
                    {
                        "state": "error",
                        "failure_type": "unknown",
                        "kestrel_last_error": reason[:500],
                    }
                )
            return 1
        return 0

    @api.model
    def _kestrel_poll_delivery_statuses(self):
        """Cron entry point: poll delivery updates for every configured company."""
        companies = self.env["res.company"].sudo().search(
            [
                ("sms_provider", "=", "kestrel"),
                ("kestrel_api_base_url", "!=", False),
                ("kestrel_api_key", "!=", False),
            ]
        )
        updated = 0
        for company in companies:
            try:
                updated += company._kestrel_poll_delivery_statuses()
            except Exception as exc:  # keep one failing company from blocking others
                _logger.warning(
                    "Kestrel delivery-status polling failed for company %s: %s",
                    company.id,
                    exc,
                )
        return updated
