"""HTTP client for the KoboReach tenant API.

This module is pure Python (no Odoo imports) so it can be unit-tested and reused.
It never logs or embeds the API key in exception messages.
"""

from __future__ import annotations

import requests

DEFAULT_TIMEOUT = 10.0


class KoboReachError(Exception):
    """Base error with a safe, user-presentable message."""

    def __init__(
        self,
        message,
        *,
        code="koboreach_error",
        status_code=None,
        fields=None,
        ambiguous=False,
    ):
        super().__init__(message)
        self.message = str(message)
        self.code = code
        self.status_code = status_code
        self.fields = fields or {}
        self.ambiguous = ambiguous

    def __str__(self):
        return self.message


class KoboReachConfigurationError(KoboReachError):
    def __init__(self, message="KoboReach API base URL and API key must be configured."):
        super().__init__(message, code="configuration_error")


class KoboReachConnectionError(KoboReachError):
    def __init__(self, message, *, ambiguous=False):
        super().__init__(message, code="network_error", ambiguous=ambiguous)


class KoboReachApiError(KoboReachError):
    def __init__(self, message, *, code="api_error", status_code=None, fields=None, ambiguous=False):
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            fields=fields,
            ambiguous=ambiguous,
        )


class KoboReachClient:
    """Small client for the KoboReach /api/v1/ tenant endpoints."""

    def __init__(self, base_url, api_key, *, timeout=DEFAULT_TIMEOUT):
        base_url = (base_url or "").strip().rstrip("/")
        api_key = (api_key or "").strip()
        if not base_url or not api_key:
            raise KoboReachConfigurationError()
        if not base_url.startswith(("http://", "https://")):
            raise KoboReachConfigurationError(
                "KoboReach API base URL must start with http:// or https://."
            )
        self.base_url = base_url
        self._api_key = api_key
        self.timeout = timeout

    def _url(self, path):
        return "%s/%s" % (self.base_url, path.lstrip("/"))

    def _request(
        self,
        method,
        path,
        *,
        params=None,
        json=None,
        idempotency_key=None,
        ambiguous_on_network_error=False,
    ):
        headers = {
            "Authorization": "Bearer %s" % self._api_key,
            "Accept": "application/json",
        }
        if json is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        try:
            response = requests.request(
                method,
                self._url(path),
                headers=headers,
                params=params,
                json=json,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise KoboReachConnectionError(
                "Could not reach KoboReach. Check the API URL and network connection.",
                ambiguous=ambiguous_on_network_error,
            ) from exc

        status = response.status_code
        try:
            payload = response.json()
        except ValueError as exc:
            raise KoboReachError(
                "KoboReach returned an unreadable response (HTTP %s)." % status,
                code="invalid_response",
                status_code=status,
                ambiguous=ambiguous_on_network_error and status >= 500,
            ) from exc

        if status >= 400:
            error = payload.get("error") if isinstance(payload, dict) else None
            if not isinstance(error, dict):
                error = {}
            raise KoboReachApiError(
                error.get("message") or "KoboReach rejected the request (HTTP %s)." % status,
                code=error.get("code") or "http_error",
                status_code=status,
                fields=error.get("fields"),
                ambiguous=ambiguous_on_network_error and status >= 500,
            )
        if not isinstance(payload, dict):
            raise KoboReachError(
                "KoboReach returned an unexpected response.",
                code="invalid_response",
                status_code=status,
            )
        return payload

    # -- endpoints ---------------------------------------------------------

    def get_balance(self):
        return self._request("GET", "balance/")

    def list_senders(self):
        return self._request("GET", "senders/")

    def estimate_message(self, message):
        return self._request("POST", "messages/estimate/", json={"message": message})

    def send_message(
        self,
        *,
        sender_id,
        to,
        message,
        idempotency_key,
        client_reference=None,
    ):
        if not idempotency_key:
            raise KoboReachError(
                "An idempotency key is required to send SMS through KoboReach.",
                code="missing_idempotency_key",
            )
        payload = {
            "sender_id": sender_id,
            "to": to,
            "message": message,
        }
        if client_reference:
            payload["client_reference"] = str(client_reference)[:120]
        return self._request(
            "POST",
            "messages/",
            json=payload,
            idempotency_key=idempotency_key,
            ambiguous_on_network_error=True,
        )

    def list_messages(self, *, since=None, limit=100):
        params = {"limit": limit}
        if since:
            params["since"] = since
        return self._request("GET", "messages/", params=params)
