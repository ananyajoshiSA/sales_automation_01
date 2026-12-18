"""Weekly review for a collection team (asked 18 Dec 2026 for Mayur's team): how the team did over the week, how each
caller performed, and how closely each caller followed the daily call list. No lead lists: team and caller numbers only.

The week is the seven days ending ``last_day``. Calls, follow-ups and enrolments come from the run's LeadSquared data
(calls to the team's collection leads only, as in the daily reports). Money comes from two downloads of the pool sheet:
the one at the start of the week and the run's own. List follow-through compares each day's call list
(``plan_<day>.json``, written by the morning build) with the calls made that day, and the leads named in each caller's
"today" items in that day's feedback cards with the calls made to them.

Rules (CLAUDE.md): a working day is 20+ dials; a caller is lagging when below 70% of the team's middle caller on 2+ of
dials, real talks (2 min+) and talk time, on 2+ days; a caller with half or more of their calls failing has a dialer
problem and is never marked lagging. Days on leave (``data/coll_daily/leave.json``) are left out.

    python -m analytics.collection_daily.weekly <run_dir> <last day YYYY-MM-DD> <start-of-week pool.xlsx> <out_dir> [--side Mayur] [--plans exports/collection_daily]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from analytics.collection_daily import facts, review
from analytics.collection_daily.caller_trend import load_leave, on_leave, period_stats
from analytics.collection_daily.management import MGMT_CSS, RECOVERED, cash_moves, month_mis, sheet_rows
from analytics.collection_daily.pdf import EXTRA_CSS, TARGET, TEAM_ADS, day_result, same_person, table
from analytics.collection_reports import CSS, e, lakh, pct, write_pdf
from integrations.timeutil import IST

WORKING_DIALS = 20      # a working day (CLAUDE.md)
LAG = 0.7               # below 70% of the team's middle caller (CLAUDE.md)
TEAM_DAY_CALLERS = 3    # a day the team worked: at least this many callers made 20+ dials
PRIORITY = (1, 2, 3, 4)  # the list's groups every caller must dial: follow-ups due, 48-hour clock, Hot, To be counselled
LIST_BAR, KEPT_BAR, RETURN_BAR = 70, 50, 50  # % below which a caller is named on page 1
GROUP_NAMES = {1: "Follow-ups due", 2: "48-hour clock running", 3: "Hot", 4: "To be counselled"}
WEEK_CSS = """
.tiles6 .tile b { font-size:14px; } td.n, th.n { text-align:right; } .flag { color:#a3390b; font-weight:bold; }
ol.acts li { margin:4px 0; }
"""


def days_of(last: date) -> list[date]:
    return [last - timedelta(days=k) for k in range(6, -1, -1)]


def list_entries(plan_path: str, side: str) -> dict[str, dict]:
    """The day's call list for one team: lead id -> {caller, group, ...}; empty when no list was built that day."""
    if not os.path.exists(plan_path):
        return {}
    return {k: v for k, v in json.load(open(plan_path))["leads"].items() if v.get("side") == side}


def list_follow_through(plans: dict[date, dict], by_id: dict[str, dict]) -> tuple[dict, dict, int]:
    """(caller -> Counter, (day, group) -> Counter, leads no longer the team's) for the priority groups of each day's
    list. A lead counts once a day: dialled, reached (real talk or paid that day), not called."""
    per_caller: dict[str, Counter] = defaultdict(Counter)
    per_group: dict[tuple, Counter] = defaultdict(Counter)
    gone = 0
    for day, plan in plans.items():
        for k, v in plan.items():
            if v["group"] not in PRIORITY:
                continue
            if k not in by_id:  # moved to another team since; its calls are not in this team's data
                gone += 1
                continue
            res = day_result(by_id[k], day)
            for c in (per_caller[v["caller"]], per_group[(day, v["group"])]):
                c["listed"] += 1
                c["dialled"] += res != "Not called"
                c["reached"] += res in ("Real talk", "Enrolled")
    return per_caller, per_group, gone


NAME_PART = re.compile(r"^\s*([^:–—(]+)")


def named_follow_through(cards: dict[date, dict], plans: dict[date, dict], by_id: dict[str, dict]) -> dict[str, Counter]:
    """caller -> Counter(named, dialled): the leads each caller's feedback card named for the day (the text before the
    colon, matched to a lead on that caller's list by name) and whether they were dialled that day."""
    out: dict[str, Counter] = defaultdict(Counter)
    for day, card in cards.items():
        plan = plans.get(day) or {}
        for caller, fb in card.items():
            mine = [by_id[k] for k, v in plan.items() if v["caller"] == caller and k in by_id]
            seen = set()
            for item in fb.get("today") or []:
                m = NAME_PART.match(item or "")
                words = {w for w in re.findall(r"[a-z]+", (m.group(1) if m else "").lower()) if len(w) > 1}
                hits = [l for l in mine if words and words <= set(re.findall(r"[a-z]+", (l["name"] or "").lower()))]
                if len(hits) != 1 or hits[0]["lead_id"] in seen:
                    continue  # a general item, or a name that fits no lead or several
                seen.add(hits[0]["lead_id"])
                out[caller]["named"] += 1
                out[caller]["dialled"] += day_result(hits[0], day) != "Not called"
    return out


def load_cards(runs_root: str, day: date, callers: set[str]) -> dict:
    """That day's feedback cards (``<runs_root>/<day>/feedback/out*.json``) for these callers."""
    out = {}
    for f in sorted(glob.glob(os.path.join(runs_root, f"{day}", "feedback", "out*.json"))):
        out.update({c: v for c, v in json.load(open(f)).items() if c in callers})
    return out


def lagging_days(daily: dict[date, dict[str, Counter]], team_days: list[date], leave: dict) -> dict[str, list[date]]:
    """caller -> team days on which the caller was below 70% of the day's middle caller on 2+ of dials, real talks and
    talk time (callers with any dials that day, not on leave)."""
    out: dict[str, list[date]] = defaultdict(list)
    for d in team_days:
        st = {c: s for c, s in daily[d].items() if s["dials"] and not on_leave(leave, c, d)}
        if len(st) < 3:
            continue
        med = {k: statistics.median(s[k] for s in st.values()) for k in ("dials", "real", "talk_secs")}
        for c, s in st.items():
            if sum(s[k] < LAG * med[k] for k in med if med[k]) >= 2:
                out[c].append(d)
    return out


def money(pool_now: str, pool_start: str, side: str, month: date, callers: list[str]) -> dict:
    """Recovery for the month's bootcamps at both downloads, and per caller: rupees received, leads newly recovered
    (paid in full, on instalments or loan disbursed) and newly dropped between the two downloads."""
    prev_month = (month - timedelta(days=1)).replace(day=1)
    now = sheet_rows(pool_now, f"{month:%B %Y}", side) + sheet_rows(pool_now, f"{prev_month:%B %Y}", side)
    start = sheet_rows(pool_start, None, side) if pool_start and os.path.exists(pool_start) else []
    who = lambda owner: next((c for c in callers if same_person(c, owner or "")), "Others (team leaders, AD or unassigned)")
    per: dict[str, Counter] = defaultdict(Counter)
    for owner, _, amt in cash_moves(now, start):
        per[who(owner)]["cash"] += amt
    before = {(r["phone"], r["bootcamp_raw"]): (r["status"] or "").lower() for r in start}
    for r in now:
        k, st = (r["phone"], r["bootcamp_raw"]), (r["status"] or "").lower()
        if k not in before:
            continue
        per[who(r["owner"])]["recovered"] += st in RECOVERED and before[k] not in RECOVERED
        per[who(r["owner"])]["dropped"] += st == "drop" and before[k] != "drop"

    def rec(pool: str) -> tuple[int, int] | None:
        try:
            _, rows, _, _ = month_mis(pool, month, [side])
        except (ValueError, KeyError):
            return None
        return (sum(r["recovered"] for r in rows), sum(r["all_teams"] for r in rows)) if rows else None
    read = lambda f: datetime.fromtimestamp(os.path.getmtime(f), IST)
    return {"per": per, "now": rec(pool_now), "start": rec(pool_start) if start else None, "has_start": bool(start),
            "read_now": read(pool_now), "read_start": read(pool_start) if start else None}


class Weekly:
    def __init__(self, side: str, run_dir: str, last: date, pool_start: str, plans_dir: str):
        self.side, self.last, self.days = side, last, days_of(last)
        self.cut = facts.read_at(run_dir)
        # each lead once: a lead in both a bootcamp and the community sheet would count its calls twice
        self.by_id = {}
        for l in facts.collect(run_dir, self.cut):
            if l["side"] == side:
                self.by_id.setdefault(l["lead_id"], l)
        self.leads = list(self.by_id.values())
        self.callers = sorted({l["caller"] for l in self.leads})
        self.tl = {l["caller"]: l["tl"] for l in self.leads}
        self.leave = load_leave()
        self.daily = {d: review.day_stats(self.leads, d) for d in self.days}
        self.team_days = [d for d in self.days if sum(s["dials"] >= WORKING_DIALS for s in self.daily[d].values()) >= TEAM_DAY_CALLERS]
        self.week = period_stats(self.leads, self.days[0], last, self.leave)
        self.lagging = lagging_days(self.daily, self.team_days, self.leave)
        self.plans = {d: p for d in self.days if (p := list_entries(os.path.join(plans_dir, f"plan_{d}.json"), side))}
        self.follow, self.by_group, self.gone = list_follow_through(self.plans, self.by_id)
        runs_root = os.path.dirname(os.path.normpath(run_dir))
        cards = {d: load_cards(runs_root, d, set(self.callers)) for d in self.plans}
        self.named = named_follow_through(cards, self.plans, self.by_id)
        self.month = facts.collection_month(run_dir) or last.replace(day=1)
        self.money = money(os.path.join(run_dir, "bootcamp_pool.xlsx"), pool_start, side, self.month, self.callers)
        self.enrolled = Counter(l["caller"] for l in self.leads if l.get("enrolled_at") and self.days[0] <= l["enrolled_at"].astimezone(IST).date() <= last)
        self.team = TEAM_ADS[side].split(" (")[0]

    # -- per caller ---------------------------------------------------------------------------------------------------
    def worked(self, c: str) -> int:
        return sum(self.daily[d][c]["dials"] >= WORKING_DIALS for d in self.team_days if c in self.daily[d])

    def absent(self, c: str) -> list[date]:
        """Team days with no dials at all from the caller, leave left out."""
        return [d for d in self.team_days if not self.daily[d][c]["dials"] and not on_leave(self.leave, c, d)]

    def dialer(self, c: str) -> bool:
        s = self.week[c]
        return bool(s["dials"]) and s["failed"] * 2 >= s["dials"]

    def d48(self, c: str) -> tuple[int, int]:
        return sum(self.daily[d][c]["d48_met"] for d in self.days), sum(self.daily[d][c]["d48_due"] for d in self.days)

    def flags(self, c: str) -> list[str]:
        out = []
        if self.dialer(c):
            return [f"Dialer problem: {self.week[c]['failed']} of {self.week[c]['dials']} calls failed"]
        if len(self.lagging.get(c, [])) >= 2:
            out.append(f"Lagging on {len(self.lagging[c])} days")
        if a := self.absent(c):
            out.append(f"No calls on {', '.join(f'{d:%a}' for d in a)}")
        f = self.follow.get(c)
        if f and f["listed"] >= 5 and pct(f["dialled"], f["listed"]) < LIST_BAR:
            out.append(f"Dialled {pct(f['dialled'], f['listed'])}% of the list")
        return out

    # -- pages --------------------------------------------------------------------------------------------------------
    def totals(self, days: list[date]) -> Counter:
        t = Counter()
        for d in days:
            for s in self.daily[d].values():
                t.update(s)
        return t

    def glance(self) -> str:
        m, t = self.money, self.totals(self.days)
        f = sum(self.follow.values(), Counter())
        per = sum(m["per"].values(), Counter())
        now, start = m["now"], m["start"]
        rec = (f"{now[0]} of {now[1]} leads recovered ({pct(*now)}%)" if now else "Recovery not available",
               (f"Target {TARGET}%. On {m['read_start']:%a %d %b} it was {start[0]} of {start[1]} ({pct(*start)}%)."
                if start else f"Target {TARGET}%.") + f" {self.month:%B}'s bootcamps, pool sheet of {m['read_now']:%a %d %b %H:%M}.")
        cash = ((f"{lakh(per['cash'])} collected", f"{per['recovered']} leads newly recovered and {per['dropped']} dropped, between the pool "
                 f"sheets of {m['read_start']:%a %d %b %H:%M} and {m['read_now']:%a %d %b %H:%M}.") if m["has_start"] else
                ("Money this week not shown", "No pool-sheet download from the start of the week."))
        nd = len(self.team_days) or 1
        tiles = [rec, cash,
                 (f"{t['dials']} dials · {t['real']} real talks", f"{round(t['dials'] / nd)} dials and {t['real'] / nd:.0f} real talks (2 min+) a day "
                  f"over {len(self.team_days)} calling days; {round(t['talk_secs'] / 3600, 1)} hours of talk."),
                 (f"{pct(f['dialled'], f['listed'])}% of the list dialled", f"{f['dialled']} of {f['listed']} priority leads on the daily lists "
                  f"(follow-ups, 48-hour, Hot, To be counselled) dialled the same day; {f['reached']} reached for a real talk or paid."),
                 (f"{t['fu_kept']} of {t['fu_due']} follow-ups kept", f"({pct(t['fu_kept'], t['fu_due'])}%) at the time saved in LeadSquared or agreed on a call."),
                 (f"{t['in_missed'] - t['in_unreturned']} of {t['in_missed']} missed calls returned", f"Leads who called and got no answer, called back "
                  f"the same day. 48-hour clock: {t['d48_met']} of {t['d48_due']} new leads had a real talk in time.")]
        return ('<div class="tiles6">' + "".join(f'<div class="tile"><b>{e(a)}</b><span>{e(b)}</span></div>' for a, b in tiles) + "</div>")

    def actions(self) -> str:
        items = []
        low = sorted(((pct(f["dialled"], f["listed"]), c) for c, f in self.follow.items() if f["listed"] >= 5 and c in self.callers
                      and pct(f["dialled"], f["listed"]) < LIST_BAR))
        if low:
            items.append("<b>Daily list not followed.</b> " + ", ".join(f"{e(c)} dialled {p}%" for p, c in low)
                         + f" of the priority leads on their lists (bar: {LIST_BAR}%). The team leader checks these callers' lists at 13:00 every day next week.")
        lag = [c for c in self.callers if len(self.lagging.get(c, [])) >= 2 and not self.dialer(c)]
        if lag:
            items.append("<b>Lagging callers.</b> " + ", ".join(f"{e(c)} ({len(self.lagging[c])} days)" for c in lag)
                         + ": below 70% of the team's middle caller on two of dials, real talks and talk time. Sit in on two calls each and set a daily dial target.")
        absent = [(c, a) for c in self.callers if (a := self.absent(c))]
        if absent:
            items.append("<b>No calls on team days.</b> " + "; ".join(f"{e(c)}: {', '.join(f'{d:%a %d}' for d in a)}" for c, a in absent)
                         + ". If this was leave, add it to the leave file so it is not counted; otherwise ask why.")
        kept = [(c, s) for c in self.callers if (s := self.week[c])["fu_due"] >= 5 and pct(s["fu_kept"], s["fu_due"]) < KEPT_BAR]
        if kept:
            items.append("<b>Follow-ups missed.</b> " + ", ".join(f"{e(c)} kept {s['fu_kept']} of {s['fu_due']}" for c, s in kept)
                         + ". A missed follow-up is a promise broken to a lead who was ready to talk.")
        ret = [(c, s) for c in self.callers if (s := self.week[c])["missed"] >= 5 and pct(s["returned"], s["missed"]) < RETURN_BAR]
        if ret:
            items.append("<b>Leads' calls not returned.</b> " + ", ".join(f"{e(c)} {s['returned']} of {s['missed']}" for c, s in ret)
                         + " returned the same day. A lead who calls us is the easiest collection; return it within the hour.")
        if dial := [c for c in self.callers if self.dialer(c)]:
            items.append("<b>Dialer problems.</b> " + ", ".join(e(c) for c in dial) + ": fix the dialer before judging these callers.")
        if not items:
            items.append("No caller fell below the bars this week.")
        return '<h2>What to act on next week</h2><ol class="acts">' + "".join(f"<li>{i}</li>" for i in items) + "</ol>"

    def by_day(self) -> str:
        rows = []
        for d in self.days:
            st = self.daily[d]
            t = sum(st.values(), Counter())
            g = sum((c for (dd, _), c in self.by_group.items() if dd == d), Counter())
            rows.append([f"{d:%a %d %b}", str(sum(s["dials"] > 0 for s in st.values())), str(t["dials"]),
                         f"{pct(t['answered'], t['dials'])}%" if t["dials"] else "—", str(t["real"]), str(round(t["talk_secs"] / 60)),
                         f"{t['fu_kept']} of {t['fu_due']}", str(t["enrolled"]),
                         f"{g['dialled']} of {g['listed']} ({pct(g['dialled'], g['listed'])}%)" if g["listed"] else
                         ("No list" if d not in self.plans else "—")])
        return ("<h2>Day by day</h2>" + table([("Day", "13%"), ("Callers who dialled", "10%"), ("Dials", "8%"), ("Answered", "9%"),
                                               ("Real talks", "9%"), ("Talk min", "9%"), ("Follow-ups kept", "12%"), ("Enrolled", "8%"),
                                               ("Priority leads on the list dialled", "22%")], rows, {i: "n" for i in range(1, 8)})
                + '<p class="muted">Real talk: answered and 2 minutes or more. Enrolled: first move to Course Enrolled in LeadSquared '
                  '(or loan done in a Note). No list on days with no daily report.</p>')

    def caller_tables(self) -> str:
        nd = len(self.team_days)
        effort, result = [], []
        for tl in sorted({self.tl[c] for c in self.callers}):
            mine = [c for c in self.callers if self.tl[c] == tl]
            effort.append(f'<tr class="grp"><td colspan="9">TL {e(tl)}</td></tr>')
            result.append(f'<tr class="grp"><td colspan="8">TL {e(tl)}</td></tr>')
            for c in mine:
                s, (m48, d48) = self.week[c], self.d48(c)
                per_day = s["dials"] / s["days"] if s["days"] else 0
                leads_day = s["lead_days"] / s["days"] if s["days"] else 0
                fl = self.flags(c)
                effort.append("<tr>" + "".join(f'<td class="{k}">{v}</td>' for k, v in [
                    ("", f"<b>{e(c)}</b>"), ("n", f"{self.worked(c)} of {nd}"), ("n", f"{per_day:.0f}"), ("n", f"{leads_day:.0f}"),
                    ("n", str(s["real"])), ("n", f"{self.totals_of(c)['talk_secs'] / 3600:.1f}"),
                    ("n", f"{s['fu_kept']} of {s['fu_due']}"), ("n", f"{s['returned']} of {s['missed']}"),
                    ("", '<span class="flag">' + e("; ".join(fl)) + "</span>" if fl else "—")]) + "</tr>")
                f, n, mo = self.follow.get(c, Counter()), self.named.get(c, Counter()), self.money["per"].get(c, Counter())
                result.append("<tr>" + "".join(f'<td class="{k}">{v}</td>' for k, v in [
                    ("", f"<b>{e(c)}</b>"),
                    ("n", f"{f['dialled']} of {f['listed']} ({pct(f['dialled'], f['listed'])}%)" if f["listed"] else "—"),
                    ("n", f"{f['reached']}" if f["listed"] else "—"),
                    ("n", f"{n['dialled']} of {n['named']}" if n["named"] else "—"),
                    ("n", f"{m48} of {d48}" if d48 else "—"), ("n", str(self.enrolled.get(c, 0))),
                    ("n", str(mo["recovered"]) if self.money["has_start"] else "—"),
                    ("n", lakh(mo["cash"]) if self.money["has_start"] else "—")]) + "</tr>")
        others = self.money["per"].get("Others (team leaders, AD or unassigned)")
        head = lambda cols: "<table><thead><tr>" + "".join(f'<th style="width:{w}">{e(h)}</th>' for h, w in cols) + "</tr></thead><tbody>"
        return ("<h2>Each caller's week: effort and quality</h2>"
                + head([("Caller", "17%"), ("Days with 20+ dials", "9%"), ("Dials a day", "8%"), ("Leads a day", "8%"), ("Real talks", "8%"),
                        ("Talk hours", "8%"), ("Follow-ups kept", "10%"), ("Leads' calls returned same day", "11%"), ("Flags", "21%")])
                + "".join(effort) + "</tbody></table>"
                + '<p class="muted">Dials a day and leads a day are averages over the days the caller made calls. Lagging: below 70% of the '
                  "team's middle caller on 2+ of dials, real talks and talk time, on 2+ days.</p>"
                + "<h2>Each caller's week: following the daily report, and results</h2>"
                + head([("Caller", "17%"), ("Priority leads on the list dialled that day", "17%"), ("Of those, real talk or paid", "11%"),
                        ("Leads named in the card's three to-dos, dialled", "13%"), ("48-hour clock: real talk in time", "11%"),
                        ("Enrolled (LeadSquared)", "9%"), ("Recovered (pool sheet)", "10%"), ("Money received", "12%")])
                + "".join(result) + "</tbody></table>"
                + ('<p class="muted">Money moved on leads held by team leaders, the AD or no caller: '
                   f'{lakh(others["cash"])} received, {others["recovered"]} recovered.</p>' if others and (others["cash"] or others["recovered"]) else ""))

    def totals_of(self, c: str) -> Counter:
        t = Counter()
        for d in self.days:
            t.update(self.daily[d].get(c, Counter()))
        return t

    def adherence(self) -> str:
        rows = []
        for g in PRIORITY:
            c = sum((v for (d, gg), v in self.by_group.items() if gg == g), Counter())
            if c["listed"]:
                rows.append([e(GROUP_NAMES[g]), str(c["listed"]), f"{c['dialled']} ({pct(c['dialled'], c['listed'])}%)",
                             f"{c['reached']} ({pct(c['reached'], c['listed'])}%)", str(c["listed"] - c["dialled"])])
        n = sum(self.named.values(), Counter())
        lists = ", ".join(f"{d:%a %d}" for d in self.plans)
        return ("<h2>Following the daily report: the team</h2>"
                + table([("On the list as", "34%"), ("Lead-days", "14%"), ("Dialled that day", "18%"), ("Real talk or paid", "18%"),
                         ("Not dialled", "16%")], rows, {i: "n" for i in range(1, 5)})
                + f'<p class="muted">Daily lists of {lists}. A lead on the list three days counts three times. The same caller is held to '
                  "the list as it was given that morning, even if the lead moved to another caller later.</p>"
                + (f"<p>Leads named in the feedback cards' three to-dos for the day: {n['dialled']} of {n['named']} dialled that day "
                   f"({pct(n['dialled'], n['named'])}%).</p>" if n["named"] else ""))

    def notes(self) -> str:
        out = [f"Calls, follow-ups and enrolments: LeadSquared, read {self.cut.astimezone(IST):%a %d %b %H:%M} IST; calls to the team's "
               "collection leads only (bootcamp and community), as in the daily reports.",
               "This week's daily reports from Tue 15 Dec to Fri 18 Dec left out the 5 Dec and 12 Dec bootcamp leads (a fault in "
               "reading the December folder, fixed on 18 Dec). Their calls are counted here; they were not on those days' lists."]
        if self.gone:
            out.append(f"{self.gone} lead-days on the lists are of leads no longer with the team and are left out of list follow-through.")
        if self.money["has_start"]:
            out.append(f"Money: pool sheet downloads of {self.money['read_start']:%a %d %b %H:%M} and {self.money['read_now']:%a %d %b %H:%M} IST; "
                       "recovered means paid in full, on instalments or loan disbursed, as the sheet's MIS counts it.")
        return '<h2>About the numbers</h2><ul class="notes">' + "".join(f"<li>{e(x)}</li>" for x in out) + "</ul>"

    def html(self) -> str:
        band = (f'<div class="band"><small>Weekly review · {e(TEAM_ADS[self.side])}</small><h1>{self.days[0]:%a %d %b} to '
                f'{self.last:%a %d %b %Y}</h1><p>How the team did, how each caller performed, and how closely each caller followed '
                "the daily report. Team and caller numbers only; the daily reports carry the leads.</p></div>")
        p1 = '<div class="page">' + band + self.glance() + self.actions() + self.by_day() + "</div>"
        p2 = '<div class="page">' + self.caller_tables() + "</div>"
        p3 = '<div class="page">' + self.adherence() + self.notes() + "</div>"
        return (f'<!doctype html><html><head><meta charset="utf-8"><title>{e(self.team)} weekly review</title>'
                f"<style>{CSS}{EXTRA_CSS}{MGMT_CSS}{WEEK_CSS}</style></head><body>{p1}{p2}{p3}</body></html>")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir"); ap.add_argument("last_day"); ap.add_argument("start_pool"); ap.add_argument("out_dir")
    ap.add_argument("--side", default="Mayur")
    ap.add_argument("--plans", default="exports/collection_daily", help="folder with the morning build's plan_<day>.json")
    a = ap.parse_args()
    last = date.fromisoformat(a.last_day)
    w = Weekly(a.side, a.run_dir, last, a.start_pool, a.plans)
    os.makedirs(a.out_dir, exist_ok=True)
    path = os.path.join(a.out_dir, f"Weekly review - {w.team} - {w.days[0]:%d %b} to {last:%d %b %Y}.pdf")
    write_pdf(w.html(), path)
    print(path)


if __name__ == "__main__":
    main()
