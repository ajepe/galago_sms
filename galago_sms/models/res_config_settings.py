from odoo import _, fields, models
from odoo.exceptions import UserError

from ..tools.koboreach_client import KoboReachError


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    sms_provider = fields.Selection(
        related="company_id.sms_provider",
        readonly=False,
        required=True,
    )
    koboreach_api_base_url = fields.Char(
        related="company_id.koboreach_api_base_url",
        readonly=False,
    )
    koboreach_api_key = fields.Char(
        related="company_id.koboreach_api_key",
        readonly=False,
        groups="base.group_system",
    )
    koboreach_default_sender_id = fields.Many2one(
        related="company_id.koboreach_default_sender_id",
        readonly=False,
        domain="[('company_id', '=', company_id), ('active', '=', True)]",
    )
    koboreach_low_balance_threshold = fields.Integer(
        related="company_id.koboreach_low_balance_threshold",
        readonly=False,
    )
    koboreach_low_balance_email = fields.Char(
        related="company_id.koboreach_low_balance_email",
        readonly=False,
    )

    def action_koboreach_test_connection(self):
        self.ensure_one()
        try:
            balance = self.company_id._koboreach_test_connection()
        except KoboReachError as exc:
            raise UserError(exc.message) from exc
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("KoboReach connection successful"),
                "message": _(
                    "Available credits: %(available)s · Held: %(held)s. Approved sender IDs synced.",
                    available=balance["available"],
                    held=balance["held"],
                ),
                "type": "success",
                "sticky": False,
            },
        }
