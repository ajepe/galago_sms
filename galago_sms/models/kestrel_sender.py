from odoo import fields, models


class KestrelSender(models.Model):
    _name = "kestrel.sender"
    _description = "Approved Kestrel sender ID"
    _order = "name, id"
    _rec_name = "name"

    name = fields.Char(string="Sender ID", required=True, readonly=True, index=True)
    remote_id = fields.Char(string="Kestrel sender ID", required=True, readonly=True, index=True)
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
        "A Kestrel sender ID can only be synced once per company.",
    )
