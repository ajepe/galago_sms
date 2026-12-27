from odoo import fields, models


class KoboReachSender(models.Model):
    _name = "koboreach.sender"
    _description = "Approved KoboReach sender ID"
    _order = "name, id"
    _rec_name = "name"

    name = fields.Char(string="Sender ID", required=True, readonly=True, index=True)
    remote_id = fields.Char(string="KoboReach sender ID", required=True, readonly=True, index=True)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        readonly=True,
        ondelete="cascade",
        index=True,
    )
    active = fields.Boolean(default=True, readonly=True)

    _company_remote_unique = models.Constraint(
        "unique(company_id, remote_id)",
        "A KoboReach sender ID can only be synced once per company.",
    )
