from __future__ import annotations

import json
from datetime import date

import pytest
import responses
from openpyxl import load_workbook

from analytics import webengage_engagement as we
from integrations.webengage import WebEngageClient, WebEngageError
from integrations.webengage.client import MCP_URL


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    for k in ("WEBENGAGE_LICENSE_CODE", "WEBENGAGE_READ_API_KEY", "WEBENGAGE_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def sse(msg: dict) -> str:
    return f"event: message\ndata: {json.dumps(msg)}\n\n"


class FakeServer:
    """A tiny MCP server: answers initialize with a session id and each tool from ``tools``."""

    def __init__(self, tools: dict):
        self.tools = tools
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, request):
        body = json.loads(request.body)
        self.calls.append((body.get("method"), body.get("params") or {}, dict(request.headers)))
        if body["method"] == "initialize":
            return 200, {"mcp-session-id": "s1", "content-type": "text/event-stream"}, sse(
                {"jsonrpc": "2.0", "id": body["id"], "result": {"serverInfo": {"name": "WebEngage MCP"}}})
        if body["method"] == "notifications/initialized":
            return 202, {}, ""
        name, args = body["params"]["name"], body["params"]["arguments"].get("params", {})
        answer = self.tools[name](args) if callable(self.tools[name]) else self.tools[name]
        result = ({"isError": True, "content": [{"type": "text", "text": answer["refuse"]}]}
                  if isinstance(answer, dict) and "refuse" in answer
                  else {"isError": False, "content": [{"type": "text", "text": json.dumps(answer)}]})
        return 200, {"content-type": "text/event-stream"}, sse({"jsonrpc": "2.0", "id": body["id"], "result": result})


def client(server: FakeServer) -> WebEngageClient:
    responses.add_callback(responses.POST, MCP_URL, callback=server)
    return WebEngageClient("in~lic", "key", max_retries=0)


def test_needs_credentials(monkeypatch):
    with pytest.raises(WebEngageError, match="WEBENGAGE_READ_API_KEY"):
        WebEngageClient()
    monkeypatch.setenv("WEBENGAGE_LICENSE_CODE", "in~lic")
    monkeypatch.setenv("WEBENGAGE_READ_API_KEY", "k")
    assert WebEngageClient().license_code == "in~lic"


@responses.activate
def test_session_headers_and_tool_answer():
    server = FakeServer({"get_account_details": {"name": "Acct", "status": "ACTIVE"}})
    assert client(server).account_details() == {"name": "Acct", "status": "ACTIVE"}
    methods = [m for m, _, _ in server.calls]
    assert methods == ["initialize", "notifications/initialized", "tools/call"]
    _, params, headers = server.calls[2]
    assert headers["x-request-account-id"] == "in~lic" and headers["x-request-api-token"] == "key"
    assert headers["mcp-session-id"] == "s1"
    assert params == {"name": "get_account_details", "arguments": {}}


@responses.activate
def test_refuses_person_level_and_unknown_tools_before_any_request():
    c = WebEngageClient("in~lic", "key")
    with pytest.raises(WebEngageError, match="PII"):
        c.call("get_user_profile", {"user_id": "x"})
    with pytest.raises(WebEngageError, match="allow-list"):
        c.call("launch_campaign", {})
    assert len(responses.calls) == 0


@responses.activate
def test_tool_refusal_raises():
    server = FakeServer({"get_reachability": {"refuse": "permission denied"}})
    with pytest.raises(WebEngageError, match="permission denied"):
        client(server).reachability()


@responses.activate
def test_campaigns_page_until_last_page_and_drop_none_filters():
    pages = {1: {"number_of_pages": 2, "campaigns": [{"id": "a"}]}, 2: {"number_of_pages": 2, "campaigns": [{"id": "b"}]}}
    server = FakeServer({"search_campaigns_with_stats": lambda p: pages[p["page_no"]]})
    assert [c["id"] for c in client(server).campaigns("emails", q="Webinar", status=None)] == ["a", "b"]
    sent = server.calls[2][1]["arguments"]["params"]
    assert sent == {"channel": "emails", "q": "Webinar", "page_size": 25, "page_no": 1}
    with pytest.raises(WebEngageError, match="Unknown channel"):
        next(WebEngageClient("l", "k").campaigns("fax"))


def test_group_kind_day_rules():
    assert we.group_of("Day 1 - Invitation - Women AI - 14th November - BPO") == "BPO"
    assert we.group_of("Day 1 - Invitation - Women AI - 14th November - Teacher's Women") == "Teachers"
    assert we.group_of("Day 3 - Recap - Women AI - 16th November - Mother's Part 2") == "Mothers part 2"
    assert we.group_of("Day 2 - Recap - Women AI - 15th November - Mother Part 1") == "Mothers part 1"
    assert we.group_of("Day 1 - Invitation - Course X - Lawyers") == "Lawyers"
    assert we.group_of(None) == we.NO_JOURNEY
    assert we.kind_of("Day 2 - Invitation to Join - X") == "Invitation"
    assert we.kind_of("Your Day 3 resources as promised") == "Resources"
    assert we.day_of("Your Day 3 resources as promised") == 3 and we.day_of("Welcome") is None


def test_ist_day_filter_uses_ist_not_utc():
    late = we.iso_utc("2026-11-13T19:00:00.000Z")   # 14 Nov 00:30 IST
    assert we.in_ist_days(late, date(2026, 11, 14), date(2026, 11, 16))
    assert not we.in_ist_days(we.iso_utc("2026-11-13T18:00:00.000Z"), date(2026, 11, 14), date(2026, 11, 16))
    assert not we.in_ist_days(None, date(2026, 11, 14), date(2026, 11, 16))


def campaign(cid, name, start, delivered, opens, clicks):
    return {"id": cid, "name": name, "start_date": start,
            "stats": {"delivered": delivered, "opens": opens, "clicks": clicks, "failed": 0, "conversion": 0}}


CAMPAIGNS = [
    campaign("c1", "Day 1 - Invitation to Join - Webinar", "2026-11-14T04:31:00.000Z", 1000, 200, 10),
    campaign("c2", "Day 1 - Invitation to Join - Webinar", "2026-11-14T04:31:00.000Z", 500, 50, 5),
    campaign("c3", "Day 1 - Recap - Webinar", "2026-11-14T15:31:00.000Z", 990, 100, 4),
    campaign("c4", "Your Day 1 resources as promised", "2026-11-14T12:00:00.000Z", 80, 30, 0),
    campaign("c5", "Day 1 - Invitation to Join - Webinar", "2026-11-01T04:31:00.000Z", 70, 7, 0),   # out of range
]
JOURNEYS = {
    "j1": {"journey_id": "j1", "name": "Day 1 - Invitation - Women AI - 14th November - BPO", "stats": {"entered": 1010},
           "created_by_user": "staff@example.com"},
    "j2": {"journey_id": "j2", "name": "Day 1 - Invitation - Women AI - 14th November - Mother Part 1", "stats": {"entered": 520}},
    "j3": {"journey_id": "j3", "name": "Day 1 - Recap - Women AI - 14th November - BPO", "stats": {"entered": 1010}},
    "jx": {"journey_id": "jx", "name": "Other journey", "stats": {"entered": 5}},
}
JOURNEY_OF = {"c1": "j1", "c2": "j2", "c3": "j3", "c4": None}


@responses.activate
def test_collect_filters_days_and_links_journeys():
    server = FakeServer({
        "search_campaigns_with_stats": {"number_of_pages": 1, "campaigns": CAMPAIGNS},
        "get_campaign_details_by_id": lambda p: {"journey_id": JOURNEY_OF[p["experiment_encoded_id"]]},
        "search_journeys": {"number_of_pages": 1, "journeys": list(JOURNEYS.values())},
    })
    campaigns, journey_of, journeys = we.collect(client(server), "Webinar", date(2026, 11, 14), date(2026, 11, 16))
    assert [c["id"] for c in campaigns] == ["c1", "c2", "c3", "c4"]
    assert journey_of == JOURNEY_OF and set(journeys) == {"j1", "j2", "j3"}
    assert "created_by_user" not in journeys["j1"] and journeys["j1"]["stats"] == {"entered": 1010}
    jsearch = [p for m, p, _ in server.calls if m == "tools/call" and p["name"] == "search_journeys"][0]
    assert jsearch["arguments"]["params"]["start_date_from"] == "2026-09-15"


def test_report_groups_reconcile_and_workbook(tmp_path):
    rows = we.build_messages(CAMPAIGNS[:4], JOURNEY_OF, JOURNEYS)
    groups = {g["group"]: g for g in we.by_group(rows)}
    bpo = groups["BPO"]
    assert (bpo["people"], bpo["messages"], bpo["delivered"], bpo["opens"]) == (1010, 2, 1990, 300)
    assert bpo["open_rate_invitation"] == pytest.approx(0.2) and bpo["open_rate_recap"] == pytest.approx(100 / 990)
    assert groups[we.NO_JOURNEY]["delivered"] == 80
    assert rows[0].sent_ist.strftime("%H:%M") == "10:01"          # 04:31 UTC shown as IST
    assert [r.kind for r in rows] == ["Invitation", "Invitation", "Resources", "Recap"]
    checklist = we.checks(rows, list(groups.values()), found=4)
    results = {name: res for name, res, _ in checklist}
    assert results["Campaigns found = rows in By message"] == "PASS"
    assert results["Every campaign linked to a journey (its group)"] == "WARN"
    assert results["Delivered: By group total = By message total"] == "PASS"
    assert results["Conversions tracked"] == "WARN"
    out = tmp_path / "r.xlsx"
    we.write_workbook(out, rows, list(groups.values()), checklist, ["About line"])
    wb = load_workbook(out)
    assert wb.sheetnames == ["By group", "By message", "Checks", "About"]
    assert wb["By group"].cell(wb["By group"].max_row, 1).value == "All"
    assert wb["By group"].cell(wb["By group"].max_row, 4).value == 1990 + 500 + 80
    assert wb["By message"].max_row == 5
