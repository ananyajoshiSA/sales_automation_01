"""Checks run before the management report is written (the user, 25 Nov 2026: "recheck all the data, it should match
the morning's report"). Every number the report shares with this morning's team leader reports is read back from those
reports' HTML and compared; the pool sheet's lead and money totals are compared with its own MIS tab; the bootcamp table
and the money received are added up again. The report is not written when anything differs.

Used by ``python -m analytics.collection_daily.management``; not run on its own.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter

TILE = re.compile(r'<div class="tile"><b>(.*?)</b><span>(.*?)</span>', re.S)


def morning_numbers(html: str) -> dict:
    """The numbers a morning team leader report printed: its tiles, page 1 counts, scorecard and caller table."""
    out: dict = {}
    for b, span in TILE.findall(html):
        if span.startswith("leads recovered this month"):
            out["recovered"], out["leads"] = map(int, re.match(r"(\d+) of (\d+)", b).groups())
        elif span.startswith("open leads to call today"):
            out["open"] = int(b)
        elif span.startswith("enrolled on"):
            out["enrolled"] = int(b)
        elif span.startswith("real talks (2 min+) of dials"):
            out["real"], out["dials"] = map(int, re.match(r"(\d+) of (\d+)", b).groups())
        elif "48-hour score" in span:
            out["met48"], out["past48"] = map(int, re.search(r"(\d+) of (\d+) leads past", span).groups())
    m = re.search(r'<h1>TL [^<]+</h1><p>(\d+) open leads', html)
    if m:
        out["open"] = int(m[1])
    for key, label in (("enrolled", "Enrolled ("), ("dials", "Dials"), ("real", "Real talks (2 min+)")):
        m = re.search(r"<td>" + re.escape(label) + r"[^<]*</td>.*?<b>(\d+)</b>", html, re.S)
        if m and key not in out:
            out[key] = int(m[1])
    m = re.search(r"Will pay today or already overdue \((\d+)\) · ₹([\d,]+)", html)
    out["due_n"], out["due_rs"] = (int(m[1]), float(m[2].replace(",", ""))) if m else (0, 0.0)
    m = re.search(r"Paid in full per the sheet, still open in LeadSquared \((\d+)\)", html)
    out["paid"] = int(m[1]) if m else 0
    for key, label in (("fu", "Follow-ups kept (call-backs saved in LeadSquared or agreed on a call, due that day)"), ("in", "Missed calls from leads, not called back")):
        m = re.search(re.escape(label) + r"</td>.*?<b>(\d+) of (\d+)</b>", html, re.S)
        if m:
            out[key] = (int(m[1]), int(m[2]))
    t = html[html.find("Team performance by caller"):]
    t = t[:t.find("</table>")]
    out["callers"] = {name: (int(d), int(r)) for name, d, r in
                      re.findall(r"<tr><td>([^<]+)</td><td class=n>(\d+)</td><td class=n>\d+%</td><td class=n>(\d+)</td>", t)}
    return out


def plan_rows(rows: dict, plan_leads: dict, side: str) -> tuple[dict, set]:
    """The report's rows that the plan file can hold for ``side``, and the ones it holds under the other team.

    A lead moved from one team's caller to the other's (a transfer after the bootcamp) stays on both teams' lists, but the
    plan file has one entry per lead, so it keeps only one team's."""
    shared = {k for k in rows if k in plan_leads and plan_leads[k]["side"] != side}
    return {k: v for k, v in rows.items() if k not in shared}, shared


def against_morning(m, out_dir: str) -> tuple[int, list[str]]:
    """(numbers checked, differences) between the management report ``m`` and the morning's reports and sheet."""
    n, wrong = 0, []

    def same(what: str, ours, theirs) -> None:
        nonlocal n
        n += 1
        if (round(ours) if isinstance(ours, float) else ours) != (round(theirs) if isinstance(theirs, float) else theirs):
            wrong.append(f"{what}: report {ours}, morning {theirs}")

    team = m.side.split(" / ")[-1]
    teamwise = os.path.join(out_dir, f"Bootcamp collections plan - {team}'s team - {m.day:%a %d %b %Y}.html")
    whole = open(teamwise, encoding="utf-8").read() if m.side == "Mayur" and os.path.exists(teamwise) else None
    keys = (("open", "enrolled", "dials", "real", "met48", "past48", "due_n", "due_rs", "paid") if whole is None else
            ("open", "enrolled", "dials", "real"))  # the team-wise PDF has no per-TL tiles or page-1 lists
    if whole is not None:  # Mayur's one team-wise PDF: the team's tiles, then each TL under a banner
        cover = morning_numbers(whole[:whole.find("<h1>TL ")])
        tot = Counter()
        for t in m.by_tl.values():
            tot.update({k: v for k, v in m.tl_numbers(t).items() if isinstance(v, int)})
        tot["open"] += tot["moved"]  # counted as enrolled here, still open in the morning report
        for k in ("open", "enrolled", "dials", "real", "met48", "past48"):
            same(f"whole team · {k}", tot[k], cover.get(k))
    for tl, t in m.by_tl.items():
        if whole is not None:
            at = whole.find(f"<h1>TL {tl}</h1>")
            nxt = whole.find("<h1>TL ", at + 5)
            html = whole[at:nxt if nxt > 0 else None] if at >= 0 else ""
            if not html:
                wrong.append(f"{tl}: not found in this morning's team report")
                continue
        else:
            path = os.path.join(out_dir, f"Collections plan - {team}'s team - TL {tl} - {m.day:%a %d %b %Y}.html")
            if not os.path.exists(path):
                wrong.append(f"{tl}: this morning's report not found ({os.path.basename(path)})")
                continue
            html = open(path, encoding="utf-8").read()
        got, ours = morning_numbers(html), m.tl_numbers(t)
        # leads counted as enrolled here are still open in the morning report, and in its paid-in-full list
        ours = {**ours, "open": ours["open"] + ours["moved"], "paid": ours["paid"] + ours["moved"]}
        for k in keys:
            same(f"{tl} · {k}", ours[k], got.get(k))
        same(f"{tl} · call-backs kept", (ours["fu_kept"], ours["fu_due"]), got.get("fu"))
        same(f"{tl} · missed calls not called back", (ours["in_unreturned"], ours["in_missed"]), got.get("in"))
        same(f"{tl} · callers with calls", {c for c, v in ours["callers"].items() if v[0]}, set(got["callers"]))
        for c, v in ours["callers"].items():
            # the morning caller table leaves out a caller with no calls that day
            same(f"{tl} · {c} calls and real talks", v, got["callers"].get(c, (0, 0)))

    plan = os.path.join(out_dir, f"plan_{m.day.isoformat()}.json")
    if os.path.exists(plan):
        # the plan also holds sales and chat/failed-payment leads (9 Dec 2026), which this report does not cover
        every = json.load(open(plan))["leads"]
        leads = {k: v for k, v in every.items() if v["side"] == m.side and v.get("kind", "collection") == "collection"}
        # the plan file is keyed by lead: a person who is both a bootcamp and a community lead is one entry there
        rows = {l["lead_id"]: j for l, j, _ in m.rows}
        mine, shared = plan_rows(rows, every, m.side)
        same("open leads in the morning plan", len(mine) + len(m.moved), len(leads))
        same("open leads by status (morning plan)", dict(Counter(j["status"] for j in mine.values()) + m.moved_status),
             dict(Counter(v["status"] for v in leads.values())))
    else:
        wrong.append(f"morning plan not found ({os.path.basename(plan)})")

    # the month's leads recovered, as this report shows them, against the morning reports' covers (team, or TLs added up)
    mt = m.month_totals()
    if whole is not None:
        same("leads recovered this month (team cover)", (mt["rec"], mt["n"]), (cover.get("recovered"), cover.get("leads")))
    else:
        tiles = [morning_numbers(open(os.path.join(out_dir, f"Collections plan - {team}'s team - TL {tl} - {m.day:%a %d %b %Y}.html"),
                                      encoding="utf-8").read()) for tl in m.by_tl]
        # leads not with any caller yet are in the team's month but in no TL's cover (the report says so)
        same("leads recovered this month (TL covers added up, with leads not with a caller)", (mt["rec"], mt["n"]),
             (sum(t.get("recovered", 0) for t in tiles) + sum(r["recovered"] for r in m.unassigned),
              sum(t.get("leads", 0) for t in tiles) + sum(r["all_teams"] for r in m.unassigned)))
    s = m.sheet_totals()
    camps = m.camps()
    same("bootcamp table · leads", sum(b["n"] for b in camps), s["n"])
    same("bootcamp table · leads still to collect", sum(b["open"] for b in camps), s["open"])
    same("bootcamp table · money still to collect", sum(b["open_rs"] for b in camps), s["open_rs"])
    same("money received · callers add up to the team", sum(m.cash_by_caller().values()), sum(a for *_, a in m.moves))
    # money received counts this month's bootcamps and the month before's, which are still collected
    same("money received · bootcamps add up to the team", sum(b["cash"] for b in camps + m.camps(m.sheet_before)), sum(a for *_, a in m.moves))
    return n, wrong
