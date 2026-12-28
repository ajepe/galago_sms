from odoo import _, fields, models
from odoo.exceptions import UserError

from ..tools.kestrel_client import KestrelError


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    sms_provider = fields.Selection(
        related="company_id.sms_provider",
        readonly=False,
        required=True,
    )
    kestrel_api_base_url = fields.Char(
        related="company_id.kestrel_api_base_url",
        readonly=False,
    )
    kestrel_api_key = fields.Char(
        related="company_id.kestrel_api_key",
        readonly=False,
        groups="base.group_system",
    )
    kestrel_default_sender_id = fields.Many2one(
        related="company_id.kestrel_default_sender_id",
        readonly=False,
        domain="[('company_id', '=', company_id), ('active', '=', True)]",
    )
    kestrel_low_balance_threshold = fields.Integer(
        related="company_id.kestrel_low_balance_threshold",
        readonly=False,
    )
    kestrel_low_balance_email = fields.Char(
        related="company_id.kestrel_low_balance_email",
        readonly=False,
    )

    def action_kestrel_test_connection(self):
        self.ensure_one()
        try:
            balance = self.company_id._kestrel_test_connection()
        except KestrelError as exc:
            raise UserError(exc.message) from exc
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Kestrel connection successful"),
                "message": _(
                    "Available credits: %(available)s · Held: %(held)s. Approved sender IDs synced.",
                    available=balance["available"],
                    held=balance["held"],
                ),
                "type": "success",
                "sticky": False,
            },
        }
