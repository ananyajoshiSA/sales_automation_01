"""Group-wise engagement for one WebEngage campaign series (for example a webinar's invitations and recaps).

Finds every campaign on a channel whose name matches the search text and that started on the given IST days,
links each to its journey (the journey name holds the audience group, e.g. ``... - 14th November - BPO``) and
writes a workbook:

* **By group**: people in the group, messages delivered, opens, clicks and their rates, conversions.
* **By message**: one row per campaign with its IST send time, group and journey.
* **Checks**: every campaign linked to a journey, totals reconcile between the two tabs. A FAIL stops (exit 3).
* **About**: when the data was read, from where, and how to read the numbers.

Read only: statistics only, no person-level data, nothing sent or changed. Open rate and click rate are
opens or clicks / delivered; mail apps that preload images inflate opens.

    python -m analytics.webengage_engagement "<campaign name text>" <out_dir> --from YYYY-MM-DD --to YYYY-MM-DD [--channel emails]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from integrations.env import load_dotenv
from integrations.timeutil import IST, now_ist

# First match wins; anything else falls back to the journey name's last " - " part.
GROUP_RULES: list[tuple[str, str]] = [
    (r"\bbpo", "BPO"),
    (r"teacher", "Teachers"),
    (r"mother.*part\s*2", "Mothers part 2"),
    (r"mother", "Mothers part 1"),
    (r"giveaway", "Webinar attendees (resources)"),
]
NO_JOURNEY = "(no journey)"


@dataclass
class Message:
    day: int | None
    kind: str
    group: str
    journey: str
    sent_ist: datetime | None
    in_journey: int | None
    delivered: int
    opens: int
    clicks: int
    failed: int
    conversions: int
    campaign: str
    campaign_id: str
    journey_id: str | None

    @property
    def not_delivered(self) -> int | None:
        return None if self.in_journey is None else self.in_journey - self.delivered


def iso_utc(s: str | None) -> datetime | None:
    """WebEngage times look like ``2026-11-16T15:31:05.000Z`` (UTC)."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def group_of(journey_name: str | None) -> str:
    if not journey_name:
        return NO_JOURNEY
    low = journey_name.lower()
    for pattern, label in GROUP_RULES:
        if re.search(pattern, low):
            return label
    return journey_name.rsplit(" - ", 1)[-1].strip() or journey_name


def kind_of(name: str) -> str:
    low = name.lower()
    for word, label in (("invitation", "Invitation"), ("reminder", "Reminder"), ("recap", "Recap"),
                        ("resources", "Resources"), ("giveaway", "Giveaway")):
        if word in low:
            return label
    return "Other"


def day_of(name: str) -> int | None:
    m = re.search(r"\bday\s*(\d+)", name, re.I)
    return int(m.group(1)) if m else None


def in_ist_days(start: datetime | None, first: date, last: date) -> bool:
    return bool(start) and first <= start.astimezone(IST).date() <= last


def build_messages(campaigns: list[dict], journey_of: dict[str, str | None], journeys: dict[str, dict]) -> list[Message]:
    rows = []
    for c in campaigns:
        s = c.get("stats") or {}
        jid = journey_of.get(c["id"])
        j = journeys.get(jid or "", {})
        start = iso_utc(c.get("start_date"))
        rows.append(Message(
            day=day_of(c["name"]), kind=kind_of(c["name"]), group=group_of(j.get("name")) if jid else NO_JOURNEY,
            journey=j.get("name") or ("(journey not found)" if jid else NO_JOURNEY),
            sent_ist=start.astimezone(IST) if start else None, in_journey=(j.get("stats") or {}).get("entered"),
            delivered=int(s.get("delivered") or 0), opens=int(s.get("opens") or 0), clicks=int(s.get("clicks") or 0),
            failed=int(s.get("failed") or 0), conversions=int(s.get("conversion") or 0),
            campaign=c["name"], campaign_id=c["id"], journey_id=jid))
    order = {"Invitation": 0, "Reminder": 1, "Resources": 2, "Giveaway": 3, "Recap": 4, "Other": 5}
    rows.sort(key=lambda r: (r.sent_ist.date() if r.sent_ist else date.max, r.day or 0, order[r.kind], r.group))
    return rows


def by_group(rows: list[Message]) -> list[dict]:
    groups: dict[str, list[Message]] = defaultdict(list)
    for r in rows:
        groups[r.group].append(r)
    out = []
    for name, rs in groups.items():
        dl, op, ck = (sum(getattr(r, k) for r in rs) for k in ("delivered", "opens", "clicks"))
        kinds = {}
        for kind in ("Invitation", "Recap"):
            ks = [r for r in rs if r.kind == kind]
            kdl = sum(r.delivered for r in ks)
            kinds[kind] = sum(r.opens for r in ks) / kdl if kdl else None
        out.append({"group": name, "people": max((r.in_journey or 0) for r in rs) or None, "messages": len(rs),
                    "delivered": dl, "opens": op, "open_rate": op / dl if dl else None, "clicks": ck,
                    "click_rate": ck / dl if dl else None, "open_rate_invitation": kinds["Invitation"],
                    "open_rate_recap": kinds["Recap"], "conversions": sum(r.conversions for r in rs)})
    return sorted(out, key=lambda g: -(g["delivered"]))


def checks(rows: list[Message], groups: list[dict], found: int) -> list[tuple[str, str, str]]:
    unlinked = [r.campaign for r in rows if r.group == NO_JOURNEY or r.journey == "(journey not found)"]
    out = [
        ("Campaigns found = rows in By message", "PASS" if found == len(rows) else "FAIL", f"{found} found, {len(rows)} rows"),
        ("Every campaign linked to a journey (its group)", "PASS" if not unlinked else "WARN",
         "all linked" if not unlinked else f"{len(unlinked)} without a group: " + "; ".join(unlinked[:5])),
    ]
    for k in ("delivered", "opens", "clicks"):
        a, b = sum(getattr(r, k) for r in rows), sum(g[k] for g in groups)
        out.append((f"{k.title()}: By group total = By message total", "PASS" if a == b else "FAIL", f"{b} vs {a}"))
    conv = sum(r.conversions for r in rows)
    out.append(("Conversions tracked", "PASS" if conv else "WARN",
                f"{conv} recorded" if conv else "0 on every message: probably no conversion goal on these campaigns"))
    return out


def write_workbook(path: Path, rows: list[Message], groups: list[dict], checklist: list[tuple[str, str, str]],
                   about: list[str]) -> None:
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E78")
    wb = Workbook()

    def sheet(ws, headers: list[str], data: list[list], pct: tuple[int, ...] = (), widths: dict[int, int] | None = None):
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = head_font, head_fill
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for r in data:
            ws.append(r)
        for col in pct:
            for (cell,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                cell.number_format = "0.0%"
        for i, h in enumerate(headers, 1):
            ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(i, max(12, min(40, len(h) + 4)))
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = "By group"
    tot = {k: sum(g[k] for g in groups) for k in ("messages", "delivered", "opens", "clicks", "conversions")}
    sheet(ws, ["Audience group", "People in group", "Messages", "Delivered", "Opens", "Open rate", "Clicks",
               "Click rate", "Open rate: invitations", "Open rate: recaps", "Conversions"],
          [[g["group"], g["people"], g["messages"], g["delivered"], g["opens"], g["open_rate"], g["clicks"],
            g["click_rate"], g["open_rate_invitation"], g["open_rate_recap"], g["conversions"]] for g in groups]
          + [["All", None, tot["messages"], tot["delivered"], tot["opens"],
              tot["opens"] / tot["delivered"] if tot["delivered"] else None, tot["clicks"],
              tot["clicks"] / tot["delivered"] if tot["delivered"] else None, None, None, tot["conversions"]]],
          pct=(6, 8, 9, 10), widths={1: 28})
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)

    sheet(wb.create_sheet("By message"),
          ["Sent (IST)", "Day", "Message", "Group", "Journey", "People in journey", "Delivered",
           "In journey, not delivered", "Opens", "Open rate", "Clicks", "Click rate", "Failed", "Conversions",
           "Campaign name"],
          [[r.sent_ist.strftime("%d %b %Y %I:%M %p") if r.sent_ist else "", r.day, r.kind, r.group, r.journey,
            r.in_journey, r.delivered, r.not_delivered, r.opens, r.opens / r.delivered if r.delivered else None,
            r.clicks, r.clicks / r.delivered if r.delivered else None, r.failed, r.conversions, r.campaign]
           for r in rows],
          pct=(10, 12), widths={1: 20, 4: 24, 5: 50, 15: 60})
    sheet(wb.create_sheet("Checks"), ["Check", "Result", "Detail"], [list(c) for c in checklist],
          widths={1: 48, 2: 10, 3: 90})
    ws = wb.create_sheet("About")
    for line in about:
        ws.append([line])
    ws.column_dimensions["A"].width = 120
    ws["A1"].font = Font(bold=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def collect(client, q: str, first: date, last: date, channel: str = "emails") -> tuple[list[dict], dict, dict]:
    """Campaigns in range, campaign id -> journey id, journey id -> journey."""
    campaigns = [c for c in client.campaigns(channel, q=q) if in_ist_days(iso_utc(c.get("start_date")), first, last)]
    journey_of = {c["id"]: (client.campaign_details(c["id"]) or {}).get("journey_id") for c in campaigns}
    wanted = {j for j in journey_of.values() if j}
    journeys: dict[str, dict] = {}
    if wanted:
        # A journey is first published before its messages go out; look back 60 days.
        for j in client.journeys(start_date_from=(first - timedelta(days=60)).isoformat(), start_date_to=last.isoformat()):
            if j.get("journey_id") in wanted:   # keep no staff names (created_by_user and the like)
                journeys[j["journey_id"]] = {k: j.get(k) for k in ("journey_id", "name", "status", "tags", "stats",
                                                                   "first_published_on")}
    return campaigns, journey_of, journeys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("query", help="text in the campaign names, e.g. 'Remote Work Revolution'")
    ap.add_argument("out_dir")
    ap.add_argument("--from", dest="first", required=True, help="first IST day, YYYY-MM-DD")
    ap.add_argument("--to", dest="last", required=True, help="last IST day, YYYY-MM-DD")
    ap.add_argument("--channel", default="emails")
    a = ap.parse_args(argv)
    first, last = date.fromisoformat(a.first), date.fromisoformat(a.last)
    load_dotenv()
    from integrations.webengage import WebEngageClient
    client = WebEngageClient()
    read_at = now_ist()
    campaigns, journey_of, journeys = collect(client, a.query, first, last, a.channel)
    if not campaigns:
        print(f"No {a.channel} campaigns matching {a.query!r} started {first}..{last} (IST).")
        return 1
    rows = build_messages(campaigns, journey_of, journeys)
    groups = by_group(rows)
    checklist = checks(rows, groups, len(campaigns))
    about = [
        f"WebEngage group-wise engagement: {a.channel} campaigns named like '{a.query}', {first:%d %b} to {last:%d %b %Y} (IST)",
        f"Read from WebEngage (India) on {read_at:%d %b %Y %I:%M %p} IST with the read-only key. Nothing was sent or changed.",
        "Statistics only: no names, phones or e-mails were read.",
        "Group = the audience in the campaign's journey name (WebEngage links each campaign to its journey).",
        "People in group = people who entered the journey; 'In journey, not delivered' = entered minus delivered.",
        "Open rate and click rate = opens or clicks / delivered. Mail apps that preload images inflate opens.",
        "Conversions are WebEngage's own: 0 means no conversion goal is set, not that nobody signed up.",
    ]
    slug = re.sub(r"[^a-z0-9]+", "_", a.query.lower()).strip("_")[:40] or "campaigns"
    out = Path(a.out_dir) / f"webengage_engagement_{slug}_{first:%Y%m%d}-{last:%Y%m%d}.xlsx"
    write_workbook(out, rows, groups, checklist, about)
    raw = out.with_suffix(".json")
    raw.write_text(json.dumps({"read_at_ist": read_at.isoformat(), "query": a.query, "channel": a.channel,
                               "campaigns": campaigns, "journey_of": journey_of, "journeys": journeys},
                              indent=1, default=str), encoding="utf-8")
    for name, result, detail in checklist:
        print(f"{result:5} {name}: {detail}")
    print(out)
    return 3 if any(r == "FAIL" for _, r, _ in checklist) else 0


if __name__ == "__main__":
    sys.exit(main())
