# Galago SMS for Odoo 20

Galago SMS is the Odoo 20 add-on for [KoboReach](https://github.com/ajepe/koboreach). It sends SMS through your prepaid KoboReach wallet from standard Odoo 20 SMS flows, with approved sender IDs, delivery-status sync and low-balance alerts.

- **Source repository:** <https://github.com/ajepe/galago_sms>
- **Supported version:** Odoo 20 only. Target self-hosted Odoo or Odoo.sh (custom modules cannot be installed on Odoo Online standard databases).
- **Module technical name:** `galago_sms`
- **Depends on:** the standard `sms` module (installed automatically).

## What it does

- Adds **KoboReach** as an SMS provider for each company.
- Stores per-company API base URL, tenant API key and default approved sender ID.
- Syncs approved sender IDs from KoboReach so only valid choices can be selected.
- Sends from the standard Odoo SMS composer, SMS templates, automated actions and notification flows.
- Uses a stable idempotency key per Odoo SMS record (`odoo:<sms.uuid>`), so a manual retry never sends a duplicate for the same record.
- Polls KoboReach every 5 minutes for delivery updates (delivered/failed/rejected) and updates Odoo SMS, notifications and trackers.
- Checks wallet balance hourly and emails a low-balance alert once per low-balance episode.
- Adds a **KoboReach** menu with a wallet/senders overview and top-up link, plus **Approved Sender IDs** list.

## Prerequisites

1. An active KoboReach workspace with credits and at least one **approved** sender ID.
2. A KoboReach API key with scopes `balance:read`, `senders:read`, `messages:read`, `messages:send` (the defaults when creating a key in the portal).
3. Outbound HTTPS access from the Odoo server to your KoboReach portal.
4. Odoo 20 with the `sms` app installed.

Create the API key in **KoboReach portal → API keys**. Copy it immediately; it is shown once.

## Installation

### Self-hosted Odoo 20

1. Clone <https://github.com/ajepe/galago_sms> or build the module zip with `make odoo-package` (produces `dist/galago_sms-1.0.0.zip`).
2. Place the `galago_sms` module folder in your Odoo addons path (for example `/opt/odoo/custom-addons/`).
3. Restart Odoo.
4. Enable developer mode, go to **Apps → Update Apps List**, search for **Galago SMS** and install it.
5. Confirm **Settings → SMS** shows KoboReach controls.

### Odoo.sh

1. Add the `galago_sms` folder to an addons directory in your Odoo.sh branch and push.
2. In the Odoo.sh build, install **Galago SMS** from Apps.

## Configuration (per company)

Go to **Settings → SMS** (or **Settings → Technical → SMS** depending on your menus).

1. Choose **SMS Provider → KoboReach**.
2. Enter **API base URL**, for example `https://portal.koboreach.ng/api/v1`.
3. Paste the **API key** (`kr_live_...`). The field is masked and restricted to system administrators.
4. Optionally set **Low-balance alert threshold** (credits; `0` disables) and **Low-balance alert email** (comma-separated; defaults to company email).
5. Click **Save**.
6. Click **Save, then test connection & sync senders** (the button tests the saved settings). A successful test shows available/held credits and creates/archives approved sender records.
7. Choose a **Default sender ID** from the synced approved sender dropdown, then save again.

For multiple companies, repeat in each company (switch company in the top bar before saving settings). Each company has its own KoboReach tenant, API key, sender IDs and wallet.

## Sending SMS

Use standard Odoo 20 features — no KoboReach-specific composer is needed:

- **SMS composer:** Discuss/Contacts/any chatter → SMS action, or the SMS composer menu.
- **SMS templates:** configure templates with the `sms.template` model and trigger them from automated actions, sales orders, invoices, etc.
- **Notifications:** Odoo flows that send SMS notifications use the selected provider automatically.

Errors surface in Odoo's SMS list/form and in SMS notifications:

| Situation | Odoo result | What to do |
|---|---|---|
| Accepted by KoboReach | SMS state **Sent** (`pending`), KoboReach message ID stored | Wait for delivery sync |
| No credits | **Error**, failure type **Insufficient Credit**, error text includes top-up link | Top up the KoboReach wallet |
| Invalid Nigerian number | **Error**, failure type **Wrong Number Format** | Correct the phone number and retry |
| Missing phone | **Error**, failure type **Missing Number** | Add the recipient phone |
| Sender ID not approved / removed | **Error** with reason | Sync senders and choose an approved default sender |
| No default sender or missing API config | **Error** with reason | Complete KoboReach settings |
| Timeout / network / 5xx during send | **Error/Exception** with "outcome unknown… not retried automatically" | Check the KoboReach portal (Messages) before manually retrying |
| Delivered (from 5-minute sync) | SMS state **Delivered**; notification **Sent** | None |
| Failed or rejected (from sync) | SMS **Error**; notification **Exception/Bounced** with reason | Review the message/number; retry only if appropriate |

Ambiguous sends are never auto-retried. A manual retry of the same Odoo SMS record reuses `odoo:<uuid>`, so KoboReach returns the original message instead of sending a duplicate.

## Scheduled jobs

The module installs two scheduled actions (`Settings → Technical → Automation → Scheduled Actions`):

| Job | Default interval | Purpose |
|---|---|---|
| KoboReach: sync SMS delivery statuses | 5 minutes | Polls `GET /api/v1/messages/?since=<cursor>` per configured company and updates Odoo |
| KoboReach: low-balance checks | 1 hour | Polls `GET /api/v1/balance/` and sends one low-balance email per episode |

Adjust intervals to your volume. Both jobs log warnings and skip a failing company without blocking others. The KoboReach menu's **Refresh balance & senders** button also syncs senders and resets the low-balance latch if the balance has recovered.

## KoboReach menu

After installation, internal users see **KoboReach** in the app menu:

- **KoboReach Wallet:** available/held credits, last checked time, approved sender list, status message, **Refresh balance & senders**, and **Buy credits** (opens the KoboReach billing portal).
- **Approved Sender IDs:** read-only list of synced approved sender IDs for allowed companies.

## Security notes

- The tenant API key is stored on `res.company` in a field restricted to `base.group_system`, masked in the settings view (`password="True"`), and never written to logs or error messages.
- The add-on calls only your KoboReach API with the tenant key; it never stores SmartSMS credentials.
- Revoke a compromised key in **KoboReach portal → API keys**, then update the company settings.
- Use HTTPS for the API base URL in production.
- End users only see sender IDs synced for their allowed companies (multi-company record rule).

## Continuous integration

GitHub Actions runs the Odoo 20 test suite in Docker (`odoo:20.0`) and builds the versioned add-on zip on every push and pull request.

## Development and tests

Run the Odoo 20 test suite in Docker from the repository root:

```bash
make odoo-test
# or
./scripts/odoo20_test.sh
```

The script starts the project's PostgreSQL service, drops/recreates a temporary `odoo20_test` database, installs `galago_sms` on `odoo:20.0` with the addon mounted at `/mnt/extra-addons`, and runs 24 tests (client HTTP behaviour, settings/sender sync, dashboard, sending/idempotency, error mapping, polling, low-balance alerts, view loading). CI runs the same tests in the `Odoo 20 add-on checks` job.

To run an interactive Odoo 20 with the add-on locally:

```bash
docker compose up -d db
docker run --rm -p 8069:8069 --network galago_sms_default \
  -e HOST=db -e USER=odoo -e PASSWORD=odoo \
  -v "$PWD/odoo-addons:/mnt/extra-addons" \
  odoo:20.0 -d odoo20_dev -i galago_sms --without-demo=True \
  --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons
```

Then open <http://localhost:8069> (default admin login `admin` / `admin` on a fresh database; change it immediately).

Build a release zip:

```bash
make odoo-package
# -> dist/galago_sms-1.0.0.zip
```

## Troubleshooting

| Symptom | Check |
|---|---|
| Settings test says API URL/key missing | Save settings before clicking test; ensure both fields are non-empty |
| "The selected sender ID is not approved" | Refresh/sync senders and choose an active approved sender |
| "Not enough credits" | Top up in the KoboReach portal; the error text includes the billing URL |
| SMS stays **Sent** (not Delivered) | Delivery updates arrive via the 5-minute cron; check **KoboReach → Approved Sender IDs** / KoboReach portal Messages, and run the cron manually |
| SMS shows "outcome unknown" | KoboReach may have accepted it despite a network error; check portal Messages before retrying to avoid duplicates |
| Low-balance email not received | Check threshold > 0, alert email/company email, and Odoo's outgoing mail server configuration |
| Module not listed in Apps | Confirm the folder is in the addons path, update Apps List, restart Odoo, use Odoo 20 |

## Compatibility note

This module defines `sms_provider` on `res.company` (KoboReach/IAP), as the official `sms_twilio` module does for Twilio. Do not install `sms_twilio` and `galago_sms` in the same Odoo database unless the provider selection is unified first.
