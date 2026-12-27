# ADR-0006: Galago SMS Odoo 20 integration path

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** KoboReach engineering

## Context

KoboReach targets Odoo 20 only for its first release. The add-on must send SMS from standard Odoo flows (SMS composer, templates, automated actions, notifications), show balance and approved senders, surface errors, and sync delivery status without requiring a public inbound endpoint on each Odoo database.

Odoo 20's `sms` module already has a provider abstraction:

- `SmsApiBase` (`addons/sms/tools/sms_api.py`) defines `_send_sms_batch(messages, delivery_reports_url=False)` and `PROVIDER_TO_SMS_FAILURE_TYPE`.
- `res.company._get_sms_api_class()` selects the provider class (`SmsApi`/IAP by default). The official `sms_twilio` module overrides this and adds an `sms_provider` selection on `res.company`.
- `sms.sms._send_with_api()` calls `sms_api._send_sms_batch()`, maps result `state` values through `IAP_TO_SMS_STATE_SUCCESS` (`success` → `pending`, `processing` → `process`, `delivered` → `sent`), and maps failures through `PROVIDER_TO_SMS_FAILURE_TYPE` into `sms.sms`/`sms.tracker`/`mail.notification`.
- `sms.sms._split_by_api()` groups records by provider. Overriding it (as `sms_twilio` does) lets each company use a different provider.
- `sms.sms._handle_call_result_hook(results)` is the extension point for storing provider message IDs before sent records are garbage-collected.
- Outgoing SMS records carry a 32-character hex `uuid` and move `outgoing` → `pending`/`error`; `sms.tracker` links to `mail.notification` and exposes state update helpers (`_action_update_from_sms_state`, `_action_update_from_provider_error`).
- `sms.sms.send()` does not retry; an error stays on the record until a user manually retries. This aligns with KoboReach's no-blind-retry rule.

## Decision

Build the add-on as a **standard Odoo 20 SMS provider extension** plus a small amount of KoboReach-specific UI, rather than overriding the composer or sending directly from custom buttons.

1. **Provider adapter.** `tools/sms_api.py` defines `SmsApiKoboReach(SmsApiBase)`. `_send_sms_batch()` loops over each SMS number and calls the KoboReach message API with:
   - the company's default approved sender ID,
   - the recipient number and body,
   - an idempotency key `odoo:<sms.uuid>` (stable across manual retries of the same record).

   Results map to Odoo states:
   - accepted → `success` (`sms.sms.state = pending`), with `koboreach_message_id`;
   - insufficient credits → `insufficient_credit` (`failure_type = sms_credit`), reason includes the top-up URL;
   - invalid phone → `wrong_number_format` (`failure_type = sms_number_format`);
   - missing phone → `sms_number_missing`;
   - sender unavailable, misconfiguration, other 4xx → named error state with clear reason;
   - network failure/timeout/5xx on send → `koboreach_ambiguous`, error text instructs staff to check the KoboReach portal before resending. Odoo never auto-retries, so no duplicate SMS is created.

2. **Company routing.** `res.company` gets `sms_provider` (`koboreach` default, `iap` fallback), `koboreach_api_base_url`, `koboreach_api_key` (system-group only), default sender, low-balance settings, poll cursor. `_get_sms_api_class()` returns `SmsApiKoboReach` for KoboReach companies. `sms.sms._split_by_api()` routes each company's records; `record_company_id` and `_get_sms_company()` preserve the owning company for queued/background sends. `koboreach` and `iap` records can coexist in one Odoo database.

3. **Do not override `sms.sms._send_with_api` or the composer.** Standard Odoo state tracking, notifications, retries and templates remain responsible for delivery UX. `sms.sms` is extended only to:
   - store `record_company_id`, `koboreach_message_id`, `koboreach_last_error`;
   - copy message IDs/error text in `_handle_call_result_hook` (and onto `sms.tracker.koboreach_message_id`);
   - add two crons: delivery sync and low-balance checks.

4. **Sender IDs are synced locally.** `koboreach.sender` stores approved sender IDs (`name`, `remote_id`, `company_id`, `active`). The company pulls them with `GET /api/v1/senders/`, upserts by remote ID, archives stale rows, and clears the default sender if archived. `koboreach_default_sender_id` is a Many2one to this model with a company constraint, so arbitrary free-text sender IDs cannot be selected. Settings/SMS composer pick from synced approved IDs only.

5. **Delivery reports use polling, not inbound webhooks to Odoo.** The webhook endpoint from ADR-0004 is unnecessary for Odoo databases behind NAT/Odoo.sh firewalls. An `ir.cron` (every 5 minutes) calls `GET /api/v1/messages/?since=<cursor>&limit=50` per configured company. Each row is matched by `koboreach_message_id` to an `sms.sms` record and/or `sms.tracker`:
   - `delivered` → Odoo `sent` (notification `sent`);
   - `failed` → Odoo `error`, notification `exception`/`sms_not_delivered`;
   - `rejected` → Odoo `error`, notification bounce/`sms_rejected`;
   - `submitted`/`processing`/`unknown` → no change;
   - never downgrade a delivered message on a later/contradictory failure.
   The per-company cursor is the API's `server_time` high-water mark; when a page fills, pagination follows the last `updated_at` and leaves the cursor at the last processed item so no rows are skipped. Poll failures log a warning without modifying the cursor.

6. **Low-balance alerts run in Odoo.** An hourly cron calls `GET /api/v1/balance/` per configured company. If `available <= koboreach_low_balance_threshold` (0 disables) and not already alerted, it creates/sends one `mail.mail` to the configured low-balance email (fallback: company email) and sets `koboreach_low_balance_alerted_at`. When the balance later exceeds the threshold, the latch resets silently; a new dip alerts again. Saving settings exposes threshold and email per company.

7. **Client security.** The Odoo-side HTTP client (`tools/koboreach_client.py`) uses `requests`, a 10-second timeout, `Authorization: Bearer <tenant key>` and `Idempotency-Key`. It never logs or embeds the API key in exception messages. The API key field on `res.company` is restricted to `base.group_system` and rendered with `password="True"` in settings.

## Consequences

**Positive**

- Works with every standard Odoo 20 SMS flow immediately: composer, SMS templates, automated actions and notifications.
- No need to fork `sms` or maintain a parallel message model; Odoo's own retry button and notification states work.
- Multi-company safe: each company can use its own KoboReach tenant/key/sender, or fall back to Odoo IAP.
- Idempotency prevents duplicate SMS even if a user manually retries the same Odoo SMS record.
- Works behind NAT/firewalls (outbound polling only).
- Fakeable/testable via patching the pure-Python client; 24 Odoo 20 tests run in Docker/CI.

**Negative / trade-offs**

- Delivery status lags up to the 5-minute cron interval, configurable in the cron record.
- Accepted `sms.sms` rows are marked `to_delete` by Odoo's standard flow and garbage-collected after months; `sms.tracker` retains the KoboReach message ID for notifications, and polling primarily updates `sms.sms` records while they exist.
- Polling is per company and paginated; very high volume may require tuning batch size/product limits.
- Defining `sms_provider` on `res.company` conflicts with installing `sms_twilio` at the same time (both modules define the same selection field); choose one provider module per Odoo database.
- Odoo Online standard databases cannot install the custom add-on; target self-hosted or Odoo.sh.

## Alternatives considered

1. **Custom "Send via KoboReach" button/wizard only** — rejected: duplicates Odoo's composer/template/notification machinery and does not cover automated actions or standard SMS flows.
2. **Monkey-patching `sms.sms._send` or replacing `send()`** — rejected: copies Odoo internals and risks breaking standard scheduling, locking and notifications; the official provider hook points exist for this purpose.
3. **Inbound webhook per Odoo database** — rejected: requires public Odoo endpoints, signing secrets per tenant and extra exposure; polling is sufficient for MVP.
4. **Free-text default sender ID field** — rejected: allows unapproved/arbitrary values; syncing `koboreach.sender` records enforces approved choices.
5. **Charging/crediting from Odoo via Odoo IAP** — out of scope; billing remains entirely in KoboReach.
