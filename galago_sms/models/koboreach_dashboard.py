from __future__ import annotations

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.koboreach_client import KoboReachError


class KoboReachDashboard(models.TransientModel):
    _name = "koboreach.dashboard"
    _description = "KoboReach wallet and sender overview"

    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company,
    )
    available_credits = fields.Integer(string="Available credits", readonly=True)
    held_credits = fields.Integer(string="Held credits", readonly=True)
    approved_senders = fields.Text(string="Approved sender IDs", readonly=True)
    topup_url = fields.Char(string="Top-up URL", readonly=True)
    last_checked_at = fields.Datetime(string="Last checked", readonly=True)
    status_message = fields.Char(string="Status", readonly=True)

    @api.model
    def _koboreach_build_vals(self, company):
        company = company.sudo()
        balance = company._koboreach_test_connection()
        senders = company.koboreach_sender_ids.filtered("active").mapped("name")
        status = _("Connected · %(count)s approved sender(s)", count=len(senders))
        default_sender = company.koboreach_default_sender_id
        if not default_sender:
            status = _(
                "%(status)s · Choose a default sender ID in settings.",
                status=status,
            )
        return {
            "available_credits": balance["available"],
            "held_credits": balance["held"],
            "approved_senders": ", ".join(senders),
            "topup_url": company._koboreach_topup_url(),
            "last_checked_at": fields.Datetime.now(),
            "status_message": status,
        }

    @api.model
    def default_get(self, fields_list):
        result = super().default_get(fields_list)
        company = self.env.company
        result["company_id"] = company.id
        result["topup_url"] = company.sudo()._koboreach_topup_url()
        try:
            result.update(self._koboreach_build_vals(company))
        except KoboReachError as exc:
            result["status_message"] = exc.message
        return result

    def _koboreach_reload(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("KoboReach"),
            "res_model": "koboreach.dashboard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_refresh(self):
        self.ensure_one()
        try:
            vals = self._koboreach_build_vals(self.company_id)
        except KoboReachError as exc:
            self.write({"status_message": exc.message[:500]})
        else:
            self.write(vals)
        return self._koboreach_reload()

    def action_open_topup(self):
        self.ensure_one()
        url = self.company_id.sudo()._koboreach_topup_url()
        if not url:
            raise UserError(_("Configure the KoboReach API base URL first."))
        return {
            "type": "ir.actions.act_url",
            "url": url,
            "target": "new",
        }
