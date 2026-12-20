"""Sales and chat/failed-payment leads in the daily reports (the user, 9 Dec 2026):

- a section per kind in a collection team's PDF (Nancy Bajaj's sales leads; Aditya's and Shivam's chat and
  failed-payment leads), kept apart from the collection figures: a caller-wise list and the Hot and warm leads' status;
- the calling team's own PDF (Independent Director course sales), in the collection report's format: the cover with
  today's leads to act on, the caller-wise list, the Hot and warm leads' status, each caller's feedback and the
  48-hour tracker of new leads.

Statuses are read from each lead's calls, transcripts, comments and Notes, as for collection leads; a lead nobody has
talked to yet, with no Notes, is Not connected (or Call-back requested when a call-back was saved).

    python -m analytics.collection_daily.sales_pdf <run_dir> <day YYYY-MM-DD> <previous plan.json> <out_dir> ["transcripts note"]
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import date, datetime, timedelta

from analytics.collection_daily import facts, morning, review
from analytics.collection_daily.__main__ import judged_on
from analytics.collection_daily.extra import CALLING, CALLING_LEAD, KIND_NAMES, kind_of, other_course_count
from analytics.collection_daily.pdf import EXTRA_CSS, day_result, lead_cell, promised, table
from analytics.collection_reports import CSS, e, pct, write_pdf
from integrations.timeutil import IST

WARM = ("counsel", "connected")
STATUS_COLS = ("hot", "counsel", "callback", "connected", "notconnected", "cold")


def status_cell(j: dict) -> str:
    return e(morning.STATUS[j["status"]])


def lead_only(l: dict) -> str:
    """The lead, for a list already grouped under its caller."""
    return f'<b>{e(l["name"] or "—")}</b> <span class="ph">{e(l["phone"])}</span><br><span class="muted">{e(l["bootcamp"])}</span>'


def per_caller(items: list, cells, caller=lambda r: r[0]["caller"]) -> list:
    """Table rows grouped by caller (the user, 11 Dec 2026: the calling team's lists caller-wise): a heading row per
    caller with how many leads, then that caller's rows in the order given."""
    out = []
    for c in sorted({caller(r) for r in items}):
        mine = [r for r in items if caller(r) == c]
        out.append(("grp", f"{c} ({len(mine)})"))
        out += [cells(r) for r in mine]
    return out


def callerwise(rows: list[tuple], leads: list[dict], day: date, yday: date, tl_of) -> str:
    """One row per caller: yesterday's work on these leads, then today's open leads by status."""
    stats = review.day_stats(leads, yday)
    out, tot = [], Counter()
    for c in sorted({l["caller"] for l in leads}, key=lambda c: (tl_of(c), c)):
        mine = [(l, j, p) for l, j, p in rows if l["caller"] == c]
        st = Counter(j["status"] for _, j, _ in mine)
        s = stats.get(c, Counter())
        fu = sum(1 for _, _, p in mine if p["group"] == 1)
        new = sum(1 for _, _, p in mine if p["group"] == 2)
        enr = sum(1 for l in leads if l["caller"] == c and review.on(l.get("enrolled_at"), yday))
        vals = [s["dials"], s["real"], round(s["talk_secs"] / 60), len(mine), *(st.get(k, 0) for k in STATUS_COLS), fu, new, enr]
        tot.update(dict(zip(range(len(vals)), vals)))
        out.append([e(c), e(tl_of(c))] + [str(v or "") for v in vals])
    out.append(["<b>Total</b>", ""] + [f"<b>{tot[i] or ''}</b>" for i in range(len(STATUS_COLS) + 7)])
    head = ([("Caller", "12%"), ("TL", "10%"), (f"Dials {yday:%a}", "5%"), ("Real talks", "5%"), ("Talk min", "5%"), ("Open leads", "5%")]
            + [(morning.STATUS[k].split(" –")[0], "5.5%") for k in STATUS_COLS] + [("Follow-ups today", "5%"), ("New: 48 h clock", "5%"),
                                                                                    (f"Enrolled {yday:%a}", "5%")])  # 90% in all
    return table(head, out, {i: "n" for i in range(2, 15)})


def hot_warm(rows: list[tuple], day: date, by_caller: bool = False) -> tuple[str, int]:
    """Hot first, then To be counselled and Connected, each by the most recent talk (under each caller with
    ``by_caller``); returns (table, how many)."""
    far = datetime.min.replace(tzinfo=IST)
    rank = {"hot": 0, "counsel": 1, "connected": 2}
    sel = sorted([r for r in rows if r[1]["status"] in rank], key=lambda r: (rank[r[1]["status"]], -(r[0]["last_real"] or far).timestamp()))
    def cells(i: int, l: dict, j: dict, p: dict) -> list:
        d = promised(j.get("payment"), day.year)
        due = (f'<b>{p["due"].astimezone(IST):%a %H:%M}</b> · ' if p.get("due") else "") + (
            f'pays {d:%d %b}' + (" (overdue)" if d < day else "") if d else "")
        return [str(i), (lead_only if by_caller else lead_cell)(l), status_cell(j), e(j.get("last_talk") or "—"), e(j.get("payment") or "—"),
                due or "—", e(j.get("next") or "—")]
    if by_caller:
        n = iter(range(1, len(sel) + 1))
        body = per_caller(sel, lambda r: cells(next(n), *r))
    else:
        body = [cells(i, *r) for i, r in enumerate(sel, 1)]
    t = table([("#", "3%"), ("Lead", "22%"), ("Status", "9%"), ("Last talk", "26%"), ("Payment", "13%"), ("When", "9%"), ("Next step", "18%")], body)
    return t, len(sel)


def kind_section(kind: str, leads: list[dict], rows: list[tuple], cut: datetime, day: date, tl_of, number: str = "") -> str:
    """A collection team PDF's page for its sales or chat/failed-payment leads."""
    yday = review.last_working_day(day)
    s = review.day_stats(leads, yday)
    y = Counter()
    for v in s.values():
        y.update(v)
    t, n_hot = hot_warm(rows, day)
    sheet = Counter((l.get("sheet_status") or "No status") for l in leads) if kind == "chatfail" else None
    intro = (f'<p>{len(rows)} open {KIND_NAMES[kind].lower()} on the callers\' lists (after their collection leads). '
             f'{yday:%A}: {y["dials"]} dials, {y["real"]} real talks (2 min+), '
             f'{sum(1 for l in leads if review.on(l.get("enrolled_at"), yday))} enrolled. These leads are not in the collection figures above.</p>')
    if kind == "chatfail":
        intro += ('<p class="muted">From the chat and failed-payment sheet (marked chatfail in LeadSquared): '
                  + " · ".join(f"{k} {v}" for k, v in sheet.most_common()) + ". A lead is done when LeadSquared shows Course Enrolled "
                  "or the sheet says Recovered, and closed on a lost stage or the sheet's Drop. Calls counted from the sheet's date.</p>")
    else:
        intro += ('<p class="muted">Open sales leads being worked: given to the caller, dialled or due a call-back in the last 7 days, or '
                  'talked to in the last 30 days. Calls counted from 30 days back.</p>')
    return (f'<div class="page"><h1>{e(number)}{e(KIND_NAMES[kind])}</h1>' + intro
            + "<h2>Caller-wise</h2>" + callerwise(rows, leads, day, yday, tl_of)
            + f"<h2>Hot and warm leads ({n_hot})</h2>"
            + ('<p class="muted">Hot = ready to pay (payment mode and date discussed). Warm = To be counselled (interested, with an objection) '
               'or Connected (talked, payment not discussed yet).</p>')
            + (t if n_hot else "<p>None yet.</p>") + "</div>")


class CallingPDF:
    """The calling team's daily PDF: Independent Director course sales."""

    def __init__(self, leads: list[dict], rows: list[tuple], prev: dict, cut: datetime, day: date, feedback: dict, notes: dict,
                 other: Counter):
        self.leads = [l for l in leads if l["side"] == CALLING]
        self.rows = [r for r in rows if r[0]["side"] == CALLING]
        self.cut, self.day, self.yday = cut, day, review.last_working_day(day)
        self.feedback, self.notes, self.other = feedback, notes, other
        self.has_list = prev.get("day") == self.yday.isoformat()
        ids = {l["lead_id"] for l in self.leads}
        self.prev = {k: v for k, v in prev.get("leads", {}).items() if k in ids} if self.has_list else {}
        self.stats = review.day_stats(self.leads, self.yday)
        self.callers = sorted({l["caller"] for l in self.leads})

    def tl_of(self, caller: str) -> str:
        return CALLING_LEAD

    def cover(self) -> str:
        y = Counter()
        for v in self.stats.values():
            y.update(v)
        past = [l for l in self.leads if self.cut > l["deadline"]]
        met = sum(l["met48"] for l in past)
        g = Counter(p["group"] for _, _, p in self.rows)
        st = Counter(j["status"] for _, j, _ in self.rows)
        enrolled = [l for l in self.leads if review.on(l.get("enrolled_at"), self.yday)]
        tiles = [(str(len(self.rows)), f"open leads to call today · {g[1]} follow-ups first, {g[2]} new leads on the 48-hour clock"),
                 (f"{st['hot']} · {st['counsel'] + st['connected']}", "Hot · warm leads (To be counselled, Connected)"),
                 (str(len(enrolled)), f"enrolled on {self.yday:%A} (LeadSquared stage)"),
                 (f"{y['real']} of {y['dials']}", f"real talks (2 min+) of dials on {self.yday:%A}"),
                 (f"{round(y['talk_secs'] / 60)} min", f"talk time on {self.yday:%A}"),
                 (f"{pct(met, len(past))}%" if past else "—", f"48-hour score: real talk within 48 h, {met} of {len(past)} leads past their deadline (target 90%)")]
        booked = sorted([r for r in self.rows if r[2]["group"] == 1 and r[2]["due"]], key=lambda r: r[2]["due"])
        pay = [r for r in self.rows if r[1]["status"] in ("hot", "counsel") and (d := promised(r[1].get("payment"), self.day.year)) and d <= self.day]
        t1 = table([("Time", "8%"), ("Lead", "27%"), ("Status", "13%"), ("Last talk", "32%"), ("Do today", "20%")],
                   per_caller(booked, lambda r: [f'<b>{r[2]["due"].astimezone(IST):%H:%M}</b>', lead_only(r[0]), status_cell(r[1]),
                                                 e(r[1].get("last_talk") or "—"), e(r[1].get("next") or "—")]))
        t2 = table([("Lead", "27%"), ("Payment plan", "28%"), ("Last talk", "25%"), ("Do today", "20%")],
                   per_caller(pay, lambda r: [lead_only(r[0]), e(r[1].get("payment") or "—"), e(r[1].get("last_talk") or "—"),
                                              e(r[1].get("next") or "—")]))
        other = sum(self.other.values())
        return ('<div class="page"><div class="band"><small>Independent Director course sales · Calling team · for '
                f'{e(CALLING_LEAD)}</small><h1>Call plan for {self.day:%A %d %B %Y}</h1>'
                f'<p>Today\'s leads to act on first, then each caller\'s numbers and open leads, the Hot and warm leads\' status, feedback for '
                'each caller and the 48-hour tracker of new leads. Every lead list is grouped by caller.</p></div>'
                '<div class="tiles6">' + "".join(f'<div class="tile"><b>{e(a)}</b><span>{e(b)}</span></div>' for a, b in tiles) + "</div>"
                + f'<h2>1 · Will pay today or already overdue ({len(pay)})</h2>' + (t2 if pay else "<p>None today.</p>")
                + f'<h2>2 · Call-backs fixed for today ({len(booked)})</h2>' + (t1 if booked else "<p>None booked.</p>")
                + f'<p class="muted">Data: LeadSquared read {self.cut.astimezone(IST):%a %d %b %H:%M} IST (calls, stage comments, disposition notes '
                f'and call-back times, comment fields, Notes). {e(self.notes.get("transcripts", ""))} The lists hold the team\'s open Independent '
                'Director course leads being worked: given to the caller, dialled or due a call-back in the last 7 days, or talked to in the last '
                '30 days. Statuses, payment plans and objections are read from each lead\'s calls, transcripts, comments and Notes.'
                + (f' Not listed: {other} open leads of other courses owned by the team ('
                   + ", ".join(f"{k} {v}" for k, v in self.other.most_common()) + '); the team sells the Independent Director course only, '
                   'so these need moving to the right team or closing.' if other else "") + "</p></div>")

    def callers_page(self) -> str:
        rows = []
        for c in self.callers:
            s = self.stats.get(c, Counter())
            rows.append([e(c), e(review.stats_line(s))])
        return ('<div class="page"><h1>2. Caller-wise</h1>'
                + callerwise(self.rows, self.leads, self.day, self.yday, self.tl_of)
                + f'<h2>{self.yday:%A} in detail</h2>' + table([("Caller", "16%"), ("Numbers", "84%")], rows)
                + self.missed() + "</div>")

    def missed(self) -> str:
        if not self.has_list:
            return f'<p class="muted">No list was made for {self.yday:%A}, so that day\'s follow-ups are not compared with a list.</p>'
        out = []
        for l in self.leads:
            p = self.prev.get(l["lead_id"])
            if p and p["group"] == 1 and day_result(l, self.yday) in ("Not called",):
                out.append((l, p))
        return ((f'<h2>Follow-ups on {self.yday:%A}\'s list not called ({len(out)})</h2>'
                 + table([("Lead", "35%"), ("Why it was on the list", "40%"), ("Status then", "25%")],
                         per_caller(out, lambda r: [lead_only(r[0]), e(r[1].get("why") or ""), e(morning.STATUS.get(r[1]["status"], ""))])))
                if out else
                f'<p>Every follow-up on {self.yday:%A}\'s list was dialled.</p>')

    def hot_page(self) -> str:
        t, n = hot_warm(self.rows, self.day, by_caller=True)
        return ('<div class="page"><h1>3. Hot and warm leads\' status</h1>'
                '<p class="muted">Hot = ready to pay (payment mode and date discussed). Warm = To be counselled (interested, with an objection) '
                'or Connected (talked, payment not discussed yet). Under each caller: Hot first, then the most recent talk.'
                + "</p>"
                + (t if n else "<p>No Hot or warm leads yet.</p>") + "</div>")

    def feedback_page(self) -> str:
        cards = []
        for c in self.callers:
            s, f = self.stats.get(c, Counter()), self.feedback.get(c)
            if not s["dials"] and not f:
                continue
            today = "".join(f"<li>{e(x)}</li>" for x in (f or {}).get("today", []))
            cards.append(f'<div class="card"><h4>{e(c)}</h4><div class="nums">{self.yday:%a}: {e(review.stats_line(s))}</div>'
                         + (f'<b>Went well:</b> {e(f.get("went_well", "—"))}<br><b>Fix:</b> {e(f.get("fix", "—"))}'
                            f'<br><b>Their three for today:</b><ol>{today}</ol>' if f else '<span class="muted">No feedback written.</span>') + "</div>")
        idle = [c for c in self.callers if not self.stats.get(c, Counter())["dials"]]
        return ('<div class="page"><h1>4. Feedback to give each caller</h1>'
                f'<p class="muted">From {self.yday:%A}\'s calls, transcripts, comments and Notes on the team\'s sales leads. Two minutes each at the huddle.</p>'
                + ("".join(cards) or f"<p>No calls to these leads on {self.yday:%A}.</p>")
                + (f'<p class="muted">No calls to these leads on {self.yday:%A}: {e(", ".join(idle))}.</p>' if idle else "") + "</div>")

    def tracker(self) -> str:
        lst = sorted([(l, j, p) for l, j, p in self.rows if l["due48"]], key=lambda r: (r[0]["deadline"], r[0]["caller"]))
        due = [r for r in lst if r[0]["deadline"] >= self.cut - timedelta(days=1)]
        lr = per_caller(due, lambda r: [lead_only(r[0]), f'{r[0]["allocated"].astimezone(IST):%a %d %b %H:%M}',
                                         (f'<span class="bad">missed {r[0]["deadline"].astimezone(IST):%a %d %b}</span>' if self.cut > r[0]["deadline"]
                                          else f'{r[0]["deadline"].astimezone(IST):%a %d %b %H:%M}'), f'{r[0]["dials"]} / {r[0]["dial_days"]}',
                                         status_cell(r[1])])
        return ('<div class="page"><h1>5. 48-hour tracker: new leads</h1><p class="muted">One real talk (answered, 2 min+) by 20:00 IST two days '
                f'after the lead reaches the caller. Target 90%. {len(lst)} open leads have no real talk yet; those given in the last few days '
                'are listed under each caller, earliest deadline first.</p>'
                + (table([("Lead", "34%"), ("Given to caller", "15%"), ("48-hour deadline", "16%"), ("Calls / days", "10%"), ("Status", "25%")], lr)
                   if lr else "<p>No new lead is on the 48-hour clock.</p>") + "</div>")

    def html(self) -> str:
        pages = [self.cover(), self.callers_page(), self.hot_page(), self.feedback_page(), self.tracker()]
        return (f'<!doctype html><html><head><meta charset="utf-8"><title>Calling team call plan</title>'
                f'<style>{CSS}{EXTRA_CSS}</style></head><body>{"".join(pages)}</body></html>')


def load_feedback(run_dir: str) -> dict:
    """The calling team's caller feedback (``<run_dir>/feedback/calling/out*.json``, apart from the collection teams': a
    caller can be in both, as Dibya is)."""
    import glob
    out = {}
    for f in sorted(glob.glob(os.path.join(run_dir, "feedback", "calling", "out*.json"))):
        out.update(json.load(open(f)))
    return out


def build(run_dir: str, day: date, prev_plan: str, out_dir: str, transcripts_note: str = "") -> str:
    cut = facts.read_at(run_dir)
    leads = [l for l in facts.collect(run_dir, cut, extras=True) if l["side"] == CALLING]
    judged = judged_on(os.path.join(run_dir, "judgements.json"), cut.astimezone(IST).date())
    rows = morning.plan(leads, judged, day, cut)
    prev = json.load(open(prev_plan)) if prev_plan not in ("", "-") and os.path.exists(prev_plan) else {"day": "", "leads": {}}
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"Sales call plan - Calling team - {day:%a %d %b %Y}.pdf")
    write_pdf(CallingPDF(leads, rows, prev, cut, day, load_feedback(run_dir), {"transcripts": transcripts_note},
                         other_course_count(run_dir)).html(), path)
    return path


if __name__ == "__main__":
    a = sys.argv[1:]
    print(build(a[0], date.fromisoformat(a[1]), a[2], a[3], a[4] if len(a) > 4 else ""))
