{
    "name": "Galago SMS",
    "version": "1.0.0",
    "summary": "Send SMS via KoboReach from Odoo 20 workflows and sync delivery status.",
    "description": """
Galago SMS for Odoo 20

Use your KoboReach prepaid SMS wallet from Odoo:
- per-company API URL, API key and default approved sender ID;
- test connection, balance display and top-up link;
- send from standard Odoo SMS composer, templates and automated actions;
- idempotent sends (no duplicates on retry of the same queued SMS);
- delivery-status polling and low-balance alerts.

The KoboReach API key is never logged. Sending uses tenant API keys, never
SmartSMS credentials.
""",
    "author": "Galago",
    "website": "https://github.com/ajepe/galago_sms",
    "category": "Marketing/SMS Marketing",
    "license": "OPL-1",
    "depends": ["sms"],
    "data": [
        "security/ir.access.csv",
        "views/res_config_settings_views.xml",
        "views/koboreach_sender_views.xml",
        "views/koboreach_dashboard_views.xml",
        "views/sms_sms_views.xml",
        "data/ir_cron.xml",
    ],
    "installable": True,
    "application": True,
    "auto_install": False,
}
