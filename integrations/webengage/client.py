"""Read-only WebEngage client: campaign, journey and channel statistics through WebEngage's MCP server.

Credentials come from the environment (root ``.env`` or the cloud environment's settings):

    WEBENGAGE_LICENSE_CODE   the account's license code (Settings > Account Setup), e.g. ``in~...``
    WEBENGAGE_READ_API_KEY   a Service Account key whose role has View Dashboard only (no PII, no export)

Facts checked against the live account (10 Dec 2026, India data centre):

* The MCP server at ``https://mcp.in.webengage.ai/mcp`` speaks JSON-RPC over HTTP. ``initialize`` returns an
  ``mcp-session-id`` header that every later call sends back; answers come as server-sent events
  (``data: {...}`` lines). The key goes in ``x-request-api-token``, the license code in ``x-request-account-id``.
* View Dashboard is enough for every statistics tool. Each tool answers JSON text in ``content[0].text``.
* ``search_campaigns_with_stats`` pages with ``page_no``/``page_size``; its ``start_date_from`` filter returned
  nothing for e-mails that did start in range, so filter dates here instead. Big date-range reports
  (``get_channel_overview_by_date`` over a month) took longer than 90 s; ask for little at a time.
* A campaign's ``journey_id`` comes only from ``get_campaign_details_by_id``; journey names carry the audience
  group (``Day 1 - Invitation - Women AI - 14th November - BPO``).

Only the tools in ``READ_TOOLS`` can be called. The per-person tools (``BLOCKED_TOOLS``) are refused here so
that names, phones and e-mails never enter this repo's reports. This client never sends, triggers or edits.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Iterator

import requests

from integrations.http import ApiError

MCP_URL = "https://mcp.in.webengage.ai/mcp"
PROTOCOL_VERSION = "2025-03-26"

READ_TOOLS = frozenset({
    "get_account_details", "get_channel_integration_status", "get_account_conversion_settings",
    "get_reachability", "get_user_count",
    "search_campaigns_with_stats", "get_campaign_aggregate_stats", "get_campaign_time_series_stats",
    "get_campaign_details_by_id", "get_channel_overview_by_date",
    "search_journeys", "get_journey_stats", "get_journey_conversion_stats",
    "get_journey_entry_exit_time_series_stats", "get_journey_campaign_time_series_stats",
    "search_segments", "search_unified_segments", "search_events", "get_event_metadata",
    "get_event_analytics", "search_funnels", "get_funnel_stats",
})
BLOCKED_TOOLS = frozenset({"get_user_profile", "get_user_activities", "get_user_event_details"})

CHANNELS = ("emails", "sms-messages", "whatsapp-messages", "push-notifications", "web-push", "rcs-messages",
            "onsite-notifications", "web-personalization", "notifications", "app-in-line", "viber-messages")


class WebEngageError(ApiError):
    pass


def _sse_payloads(text: str) -> list[dict]:
    """JSON-RPC messages in a response: SSE ``data:`` lines, or the whole body when it is plain JSON."""
    out = [json.loads(line[5:].strip()) for line in text.splitlines() if line.startswith("data:") and line[5:].strip()]
    if out:
        return out
    text = text.strip()
    return [json.loads(text)] if text.startswith("{") else []


class WebEngageClient:
    def __init__(
        self,
        license_code: str | None = None,
        api_key: str | None = None,
        url: str = MCP_URL,
        timeout: float = 120,
        max_retries: int = 2,
        session: requests.Session | None = None,
    ):
        self.license_code = license_code or os.environ.get("WEBENGAGE_LICENSE_CODE")
        self.api_key = api_key or os.environ.get("WEBENGAGE_READ_API_KEY")
        if not (self.license_code and self.api_key):
            raise WebEngageError("Missing credentials: set WEBENGAGE_LICENSE_CODE and WEBENGAGE_READ_API_KEY")
        self.url = url
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self._sid: str | None = None
        self._next_id = 1

    # ------------------------------------------------------------------ transport

    def _post(self, body: dict, label: str) -> requests.Response:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "x-request-account-id": self.license_code, "x-request-api-token": self.api_key}
        if self._sid:
            headers["mcp-session-id"] = self._sid
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.post(self.url, data=json.dumps(body), headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                raise WebEngageError(f"{label} failed: {type(exc).__name__}") from exc
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < self.max_retries:
                time.sleep(2**attempt)
                continue
            if not resp.ok:
                raise WebEngageError(f"{label} returned HTTP {resp.status_code}: {resp.text[:300]}", resp.status_code)
            return resp
        raise WebEngageError(f"{label} failed")  # pragma: no cover

    def _rpc(self, method: str, params: dict | None, label: str) -> Any:
        self._next_id += 1
        resp = self._post({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params or {}}, label)
        for msg in _sse_payloads(resp.text):
            if msg.get("id") != self._next_id:
                continue
            if "error" in msg:
                raise WebEngageError(f"{label}: {str(msg['error'])[:300]}", resp.status_code, msg["error"])
            return msg.get("result"), resp
        raise WebEngageError(f"{label}: no answer in response", resp.status_code)

    def connect(self) -> str:
        """Open an MCP session (once); returns the server's name."""
        if self._sid:
            return ""
        result, resp = self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                                "clientInfo": {"name": "sales-automation-read", "version": "1"}},
                                 "initialize")
        self._sid = resp.headers.get("mcp-session-id")
        if not self._sid:
            raise WebEngageError("initialize: server sent no mcp-session-id")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, "notifications/initialized")
        return (result or {}).get("serverInfo", {}).get("name", "")

    def call(self, tool: str, params: dict | None = None) -> Any:
        """Run one read-only tool and return its parsed JSON answer."""
        if tool in BLOCKED_TOOLS:
            raise WebEngageError(f"{tool} reads one person's details; this client keeps PII out")
        if tool not in READ_TOOLS:
            raise WebEngageError(f"{tool} is not on the read-only allow-list")
        self.connect()
        args = {} if params is None else {"params": {k: v for k, v in params.items() if v is not None}}
        result, _ = self._rpc("tools/call", {"name": tool, "arguments": args}, f"tool {tool}")
        text = "".join(c.get("text", "") for c in (result or {}).get("content", []) if c.get("type", "text") == "text")
        if (result or {}).get("isError"):
            raise WebEngageError(f"tool {tool} refused: {text[:300]}")
        try:
            return json.loads(text)
        except ValueError:
            return text

    # ------------------------------------------------------------------ reads

    def account_details(self) -> dict:
        return self.call("get_account_details")

    def channel_status(self) -> dict:
        return self.call("get_channel_integration_status")

    def reachability(self) -> dict:
        return self.call("get_reachability", {})

    def campaigns(self, channel: str = "emails", q: str | None = None, page_size: int = 25,
                  max_pages: int = 40, **filters: Any) -> Iterator[dict]:
        """Every campaign (with its stats) on ``channel`` whose name matches ``q``, page by page."""
        if channel not in CHANNELS:
            raise WebEngageError(f"Unknown channel {channel!r}; use one of {', '.join(CHANNELS)}")
        for page in range(1, max_pages + 1):
            data = self.call("search_campaigns_with_stats",
                             {"channel": channel, "q": q, "page_size": page_size, "page_no": page, **filters}) or {}
            yield from data.get("campaigns") or []
            if page >= (data.get("number_of_pages") or 0):
                return
        raise WebEngageError(f"more than {max_pages} pages of campaigns; narrow the search")

    def campaign_details(self, campaign_id: str) -> dict:
        return self.call("get_campaign_details_by_id", {"experiment_encoded_id": campaign_id,
                                                        "include_segment": False, "include_conversion": True})

    def journeys(self, page_size: int = 50, max_pages: int = 40, **filters: Any) -> Iterator[dict]:
        for page in range(1, max_pages + 1):
            data = self.call("search_journeys", {"page_size": page_size, "page_no": page, **filters}) or {}
            yield from data.get("journeys") or []
            if page >= (data.get("number_of_pages") or 0):
                return
        raise WebEngageError(f"more than {max_pages} pages of journeys; narrow the search")
