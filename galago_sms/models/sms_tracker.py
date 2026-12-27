from odoo import fields, models


class SmsTracker(models.Model):
    _inherit = "sms.tracker"

    koboreach_message_id = fields.Char(
        string="KoboReach message ID",
        readonly=True,
        copy=False,
        index=True,
    )
