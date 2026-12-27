#!/usr/bin/env bash
# Run the Galago SMS Odoo 20 add-on test suite in a throw-away Odoo container.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_NETWORK="${ODOO_TEST_NETWORK:-galago_sms_default}"
ODOO_DB="${ODOO_TEST_DB:-odoo20_test}"
ODOO_IMAGE="${ODOO_IMAGE:-odoo:20.0}"
LOG_FILE="${ODOO_TEST_LOG:-/tmp/galago-sms-odoo20-test.log}"

cd "$ROOT_DIR"

docker compose up -d db >/dev/null
for _ in $(seq 1 60); do
  if docker compose exec -T db pg_isready -U odoo -d postgres >/dev/null 2>&1; then break; fi
  sleep 0.5
done
docker compose exec -T db dropdb -U odoo --if-exists "$ODOO_DB" >/dev/null

echo "Running Galago SMS Odoo 20 add-on tests (database: $ODOO_DB, image: $ODOO_IMAGE)…"
set +e
docker run --rm \
  --network "$COMPOSE_NETWORK" \
  -e HOST=db -e USER=odoo -e PASSWORD=odoo \
  -v "$ROOT_DIR:/mnt/extra-addons:ro" \
  "$ODOO_IMAGE" \
  -d "$ODOO_DB" \
  -i galago_sms \
  --without-demo=True \
  --test-enable \
  --test-tags=/galago_sms \
  --stop-after-init \
  --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons \
  --log-level=test >"$LOG_FILE" 2>&1
STATUS=$?
set -e

grep -E "Starting Test|tests when loading|ERROR|CRITICAL|FAIL:" "$LOG_FILE" || true
if [ "$STATUS" -ne 0 ]; then
  echo "Odoo tests failed (exit $STATUS). Full log: $LOG_FILE" >&2
  tail -n 80 "$LOG_FILE" >&2
  exit "$STATUS"
fi
echo "Odoo tests passed. Full log: $LOG_FILE"
