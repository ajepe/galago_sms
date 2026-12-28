from __future__ import annotations

import logging
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..tools.kestrel_client import (
    KestrelClient,
    KestrelConfigurationError,
    KestrelError,
)
from ..tools.sms_api import SmsApiKestrel

_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = "res.company"

    sms_provider = fields.Selection(
        selection=[
            ("kestrel", "Kestrel"),
            ("iap", "Send via Odoo (IAP)"),
        ],
        string="SMS Provider",
        default="kestrel",
        required=True,
    )
    kestrel_api_base_url = fields.Char(
        string="Kestrel API base URL",
        help="Example: https://portal.kestrel.ng/api/v1",
        copy=False,
    )
    kestrel_api_key = fields.Char(
        string="Kestrel API key",
        groups="base.group_system",
        copy=False,
    )
    kestrel_default_sender_id = fields.Many2one(
        "kestrel.sender",
        string="Default sender ID",
        domain="[('company_id', '=', id), ('active', '=', True)]",
        ondelete="set null",
        copy=False,
        help="Approved sender ID used for SMS sent from this company.",
    )
    kestrel_sender_ids = fields.One2many(
        "kestrel.sender",
        "company_id",
        string="Approved sender IDs",
    )
    kestrel_low_balance_threshold = fields.Integer(
        string="Low-balance alert threshold (credits)",
        default=50,
        help="Send an alert when available credits fall to or below this value. Set 0 to disable.",
    )
    kestrel_low_balance_email = fields.Char(
        string="Low-balance alert email",
        help="Comma-separated recipients. Defaults to the company email address if empty.",
    )
    kestrel_low_balance_alerted_at = fields.Datetime(
        string="Low-balance alert sent at",
        readonly=True,
        copy=False,
    )
    kestrel_poll_cursor = fields.Char(
        string="Delivery sync cursor",
        readonly=True,
        copy=False,
    )

    @api.constrains("kestrel_default_sender_id")
    def _check_kestrel_default_sender_company(self):
        for company in self:
            sender = company.kestrel_default_sender_id
            if sender and sender.company_id != company:
                raise ValidationError(
                    _("The default sender ID must belong to the same company.")
                )

    def _get_sms_api_class(self):
        self.ensure_one()
        if self.sms_provider == "kestrel":
            return SmsApiKestrel
        return super()._get_sms_api_class()

    def _kestrel_client(self):
        self.ensure_one()
        company = self.sudo()
        base_url = (company.kestrel_api_base_url or "").strip()
        api_key = (company.kestrel_api_key or "").strip()
        if not base_url or not api_key:
            raise KestrelConfigurationError(
                _(
                    "Kestrel is not configured for %(company)s. Enter the API base URL "
                    "and API key in Kestrel settings.",
                    company=company.name,
                )
            )
        return KestrelClient(base_url, api_key)

    def _kestrel_portal_base_url(self):
        self.ensure_one()
        base = (self.sudo().kestrel_api_base_url or "").strip().rstrip("/")
        if not base:
            return ""
        suffix = "/api/v1"
        if base.endswith(suffix):
            return base[: -len(suffix)]
        parts = urlsplit(base)
        if parts.scheme and parts.netloc:
            return "%s://%s" % (parts.scheme, parts.netloc)
        return ""

    def _kestrel_topup_url(self):
        self.ensure_one()
        portal = self._kestrel_portal_base_url()
        return "%s/portal/billing/" % portal if portal else ""

    def _kestrel_sync_senders(self, client=None):
        """Sync approved sender IDs from Kestrel into local read-only records."""
        self.ensure_one()
        company = self.sudo()
        client = client or company._kestrel_client()
        response = client.list_senders()
        results = response.get("results") if isinstance(response, dict) else []
        Sender = self.env["kestrel.sender"].sudo().with_context(active_test=False)
        kept_ids = []
        for item in results or []:
            remote_id = str(item.get("id") or "").strip()
            value = str(item.get("value") or "").strip().upper()
            if not remote_id or not value:
                continue
            sender = Sender.search(
                [("company_id", "=", company.id), ("remote_id", "=", remote_id)],
                limit=1,
            )
            if sender:
                sender.write({"name": value, "active": True})
            else:
                sender = Sender.create(
                    {
                        "name": value,
                        "remote_id": remote_id,
                        "company_id": company.id,
                        "active": True,
                    }
                )
            kept_ids.append(sender.id)

        stale = Sender.search(
            [
                ("company_id", "=", company.id),
                ("active", "=", True),
                ("id", "not in", kept_ids),
            ]
        )
        if stale:
            stale.write({"active": False})

        default_sender = company.kestrel_default_sender_id
        if default_sender and default_sender.id not in kept_ids:
            company.write({"kestrel_default_sender_id": False})
        return Sender.browse(kept_ids)

    def _kestrel_apply_balance(self, available_credits):
        """Reset the low-balance alert latch when the wallet recovers or alerts are disabled."""
        self.ensure_one()
        company = self.sudo()
        threshold = company.kestrel_low_balance_threshold
        if (threshold <= 0 or available_credits > threshold) and company.kestrel_low_balance_alerted_at:
            company.write({"kestrel_low_balance_alerted_at": False})

    def _kestrel_test_connection(self, sync_senders=True):
        """Fetch the wallet balance, optionally sync approved senders and return the balance."""
        self.ensure_one()
        company = self.sudo()
        client = company._kestrel_client()
        balance = client.get_balance()
        if sync_senders:
            company._kestrel_sync_senders(client=client)
        available = int(balance.get("available") or 0)
        company._kestrel_apply_balance(available)
        return {
            "available": available,
            "held": int(balance.get("held") or 0),
            "total": int(balance.get("total") or 0),
            "price_version": balance.get("price_version") or "",
        }

    def _kestrel_check_low_balance(self):
        """Send one low-balance email when the wallet falls to/below threshold; reset on recovery."""
        self.ensure_one()
        company = self.sudo()
        threshold = company.kestrel_low_balance_threshold
        if threshold <= 0:
            company._kestrel_apply_balance(10**9)
            return False
        balance = company._kestrel_client().get_balance()
        available = int(balance.get("available") or 0)
        company._kestrel_apply_balance(available)
        if available > threshold or company.kestrel_low_balance_alerted_at:
            return False

        recipients = (company.kestrel_low_balance_email or company.email or "").strip()
        if not recipients:
            _logger.warning(
                "Kestrel low-balance alert skipped for company %s: no alert email configured.",
                company.id,
            )
            return False

        topup_url = company._kestrel_topup_url()
        body = (
            "<p>Hello,</p>"
            "<p>The Kestrel SMS wallet for <strong>%s</strong> is running low.</p>"
            "<p>Available credits: <strong>%s</strong><br/>"
            "Alert threshold: %s</p>"
            "<p>Top up to keep Odoo messages, reminders and receipts flowing: "
            '<a href="%s">%s</a></p>'
            "<p>Kestrel — Every kobo reaches.</p>"
        ) % (
            xml_escape(company.name or ""),
            available,
            threshold,
            xml_escape(topup_url or "#"),
            xml_escape(topup_url or "Open the Kestrel portal"),
        )
        mail = (
            self.env["mail.mail"]
            .sudo()
            .create(
                {
                    "subject": "Kestrel low SMS balance: %s credits left" % available,
                    "body_html": body,
                    "email_to": recipients,
                    "auto_delete": False,
                }
            )
        )
        try:
            mail.send(raise_exception=False)
        except Exception:  # pragma: no cover - SMTP failure should not break cron
            _logger.exception(
                "Could not send Kestrel low-balance email for company %s", company.id
            )
        company.write({"kestrel_low_balance_alerted_at": fields.Datetime.now()})
        return True

    @api.model
    def _kestrel_check_all_low_balances(self):
        companies = self.sudo().search(
            [
                ("sms_provider", "=", "kestrel"),
                ("kestrel_low_balance_threshold", ">", 0),
                ("kestrel_api_base_url", "!=", False),
                ("kestrel_api_key", "!=", False),
            ]
        )
        alerted = 0
        for company in companies:
            try:
                if company._kestrel_check_low_balance():
                    alerted += 1
            except KestrelError as exc:
                _logger.warning(
                    "Kestrel low-balance check failed for company %s: %s",
                    company.id,
                    exc.message,
                )
        return alerted

    def _kestrel_poll_delivery_statuses(self, batch_limit=50, max_pages=20):
        """Poll Kestrel for message updates since the stored cursor and update Odoo SMS records."""
        self.ensure_one()
        company = self.sudo()
        client = company._kestrel_client()
        Sms = self.env["sms.sms"]
        initial_since = company.kestrel_poll_cursor or None
        since = initial_since
        first_server_time = None
        cursor = initial_since
        updated = 0

        for page in range(max_pages):
            response = client.list_messages(since=since, limit=batch_limit)
            rows = response.get("results") or []
            server_time = response.get("server_time")
            if page == 0:
                first_server_time = server_time
            for row in rows:
                updated += Sms._kestrel_apply_delivery_row(row)
            if len(rows) < batch_limit:
                cursor = server_time or (rows[-1].get("updated_at") if rows else since)
                break
            since = rows[-1].get("updated_at") or since
            if page == max_pages - 1:
                # Backlog not fully drained: resume from the last processed update next run.
                cursor = since

        if first_server_time and cursor != since:
            cursor = first_server_time
        if cursor:
            company.write({"kestrel_poll_cursor": cursor})
        return updated
