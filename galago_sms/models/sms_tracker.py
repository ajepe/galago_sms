from odoo import fields, models


class SmsTracker(models.Model):
    _inherit = "sms.tracker"

    kestrel_message_id = fields.Char(
        string="Kestrel message ID",
        readonly=True,
        copy=False,
        index=True,
    )
