"""Weekly review for a collection team (asked 18 Dec 2026 for Mayur's team): how the team did over the week, how each
caller performed, and how closely each caller followed the daily call list. Added the same day at the user's request:
each head's performance (bootcamp and community collections; fresh leads once defined), how recovered leads paid (one
shot, instalments, EMI, loan), the leads behind missed follow-ups and leads' calls not returned, and a report card.

The week is the seven days ending ``last_day``. Calls, follow-ups and enrolments come from the run's LeadSquared data
(calls to the team's collection leads only, as in the daily reports). Money comes from two downloads of the pool sheet:
the one at the start of the week and the run's own. List follow-through compares each day's call list
(``plan_<day>.json``, written by the morning build) with the calls made that day, and the leads named in each caller's
"today" items in that day's feedback cards with the calls made to them.

Community money comes from the community sheet downloaded with each run (``community/community.xlsx``), compared the
same way. EMI is a loan disbursed through PayU or Shopse (card and cardless EMI platforms); every other financier is a
loan (the sheet marks both "disbursed"; the split is ours, see ``EMI_PARTNERS``).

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
from analytics.collection_daily.caller_trend import day_of, load_leave, on_leave, period_stats
from analytics.collection_daily.morning import STATUS
from analytics.collection_daily.management import MGMT_CSS, RECOVERED, cash_moves, month_mis, sheet_rows
from analytics.collection_daily.pdf import EXTRA_CSS, TARGET, TEAM_ADS, day_result, same_person, table
from analytics.collection_reports import CSS, e, lakh, pct, write_pdf
from analytics.collections.sheets import read_community
from integrations.timeutil import IST

WORKING_DIALS = 20      # a working day (CLAUDE.md)
LAG = 0.7               # below 70% of the team's middle caller (CLAUDE.md)
TEAM_DAY_CALLERS = 3    # a day the team worked: at least this many callers made 20+ dials
PRIORITY = (1, 2, 3, 4)  # the list's groups every caller must dial: follow-ups due, 48-hour clock, Hot, To be counselled
LIST_BAR, KEPT_BAR, RETURN_BAR = 70, 50, 50  # % below which a caller is named on page 1
GROUP_NAMES = {1: "Follow-ups due", 2: "48-hour clock running", 3: "Hot", 4: "To be counselled"}
WEEK_CSS = """
.tiles6 .tile b { font-size:14px; } td.n, th.n { text-align:right; } .flag { color:#a3390b; font-weight:bold; }
ol.acts li { margin:4px 0; } .g { color:#1F4E46; font-weight:bold; } .o { color:#9a6b00; } .p { color:#a3390b; font-weight:bold; }
table.card td { padding:3px 4px; } .lead td { font-size:8.4px; }
"""
EMI_PARTNERS = ("payu", "shopse")  # card and cardless EMI platforms; every other financier counts as a loan
MODES = ("One shot", "Instalments", "EMI", "Loan", "Paid, mode not stated")
HEADS = ("Bootcamp collections", "Community collections")
OTHERS = "Others (team leaders, AD or unassigned)"


def days_of(last: date) -> list[date]:
    return [last - timedelta(days=k) for k in range(6, -1, -1)]


def list_entries(plan_path: str, side: str) -> dict[str, dict]:
    """The day's collection call list for one team: lead id -> {caller, group, ...}; empty when no list was built that
    day. The sales and chat-failure leads some teams' lists also carry (kind "sales" / "chatfail") are not collection
    work and stay out of this review."""
    if not os.path.exists(plan_path):
        return {}
    return {k: v for k, v in json.load(open(plan_path))["leads"].items()
            if v.get("side") == side and v.get("kind", "collection") == "collection"}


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


# -- how recovered leads paid -----------------------------------------------------------------------------------------
def financier(payment_mode: str) -> str:
    """"Amount received from Fibe" or "Fibe" -> "Fibe"; "" for LawSikho, instalments and booking fees."""
    p = re.sub(r"(?i)^amount\s+(received|recovered)\s+(from|in)\s*", "", (payment_mode or "").strip()).strip()
    return "" if not p or re.search(r"(?i)lawsikho|install?ment|booking", p) else p


def mode_of(status: str, payment_mode: str) -> str | None:
    """How a recovered lead paid (one of ``MODES``); None when the lead is not recovered."""
    st, pm = (status or "").strip().lower(), (payment_mode or "").lower()
    if st not in RECOVERED:
        return None
    if st == "one shot" or "one shot" in pm:
        return "One shot"
    if st == "installments" or re.search(r"install?ment", pm):
        return "Instalments"
    f = financier(payment_mode).lower()
    return ("EMI" if f in EMI_PARTNERS else "Loan") if f else "Paid, mode not stated"


def community_rows(path: str, side: str) -> list[dict]:
    """The community sheet's rows of one team (its "Verticals" column, "Team Mayur" / "Team Anmol")."""
    if not path or not os.path.exists(path):
        return []
    words = [w for w in re.split(r"[^a-z]+", side.lower()) if w]
    return [r for r in read_community(path)[0] if any(w in (r.get("vertical") or "").lower() for w in words)]


def row_key(r: dict) -> tuple:
    return r["phone"], r.get("bootcamp_raw") or r.get("community_raw") or r.get("course") or ""


def sheet_week(now: list[dict], start: list[dict]) -> dict[str, Counter]:
    """owner -> Counter(cash, recovered, dropped, and one count per payment mode of the newly recovered) between two
    downloads, for leads already in the older one (a lead added since paid its booking fee at the sale)."""
    before, got = defaultdict(float), {}
    for r in start:
        before[row_key(r)] += r["received"] or 0
        got[row_key(r)] = (r["status"] or "").strip().lower()
    out: dict[str, Counter] = defaultdict(Counter)
    paid = defaultdict(float)
    for r in now:
        paid[row_key(r)] += r["received"] or 0
    for r in now:
        k, st = row_key(r), (r["status"] or "").strip().lower()
        if k not in got:
            continue
        o = out[r["owner"] or ""]
        if abs(paid[k] - before[k]) >= 1:
            o["cash"] += paid[k] - before[k]
            paid[k] = before[k]  # a lead in two rows is counted once
        if st in RECOVERED and got[k] not in RECOVERED:
            o["recovered"] += 1
            o[mode_of(r["status"], r.get("payment_mode"))] += 1
        o["dropped"] += st == "drop" and got[k] != "drop"
    return out


def month_modes(rows: list[dict]) -> tuple[Counter, Counter, Counter]:
    """(recovered leads per mode, rupees received per mode, recovered leads per financier) of the rows."""
    n, amt, fin = Counter(), Counter(), Counter()
    for r in rows:
        if m := mode_of(r["status"], r.get("payment_mode")):
            n[m] += 1
            amt[m] += r["received"] or 0
            if m in ("EMI", "Loan"):
                fin[financier(r.get("payment_mode"))] += 1
    return n, amt, fin


# -- the leads behind the misses ----------------------------------------------------------------------------------------
def missed_follow_ups(leads: list[dict], first: date, last: date, leave: dict, cut: datetime) -> list[dict]:
    """Every follow-up due in the week and not kept, with the dials made on its day (a saved call-back is kept only by a
    dial from 15 minutes before to 2 hours after its time) and the first dial after it; days the caller was on leave
    left out, as in ``period_stats``."""
    out = []
    for l in leads:
        for f in l["follow_ups"]:
            d = day_of(f["due"])
            if f["kept"] is not False or not first <= d <= last or on_leave(leave, l["caller"], d):
                continue
            nxt = min((c["t"] for c in l["calls"] if c["out"] and f["due"] < c["t"] <= cut), default=None)
            that_day = [c["t"] for c in l["calls"] if c["out"] and c["t"] > f["set_at"] and day_of(c["t"]) == d and c["t"] <= cut]
            out.append({"lead": l, "due": f["due"], "source": f.get("source", "lsq"), "next": nxt, "that_day": that_day,
                        "note": f.get("note") or ""})
    return sorted(out, key=lambda x: (x["lead"]["tl"], x["lead"]["caller"], x["due"]))


def off_day_follow_ups(leads: list[dict], days: list[date], team_days: list[date], cut: datetime) -> int:
    """A follow-up falling on a day of the week the team did not work (no list, few dials: Saturday, Sunday) is kept by a
    call on the next day the team worked. Changes the leads' follow-ups in place; returns how many it kept."""
    moved = 0
    for l in leads:
        dials = [c["t"] for c in l["calls"] if c["out"] and c["t"] <= cut]
        fus = []
        for f in l["follow_ups"]:
            d = day_of(f["due"])
            nxt = min((t for t in team_days if t > d), default=None)
            if f["kept"] is False and d in days and d not in team_days and nxt and any(day_of(t) == nxt for t in dials):
                f = {**f, "kept": True, "next_working_day": True}
                moved += 1
            fus.append(f)
        l["follow_ups"] = fus
    return moved


def unreturned_calls(leads: list[dict], first: date, last: date, leave: dict, cut: datetime) -> list[dict]:
    """Per lead and day: the lead's calls we missed and did not return that day, with when we called back (if at all)."""
    out = []
    for l in leads:
        days: dict[date, list] = defaultdict(list)
        for c in l["calls"]:
            d = day_of(c["t"])
            if not c["out"] and not c["answered"] and first <= d <= last and not on_leave(leave, l["caller"], d):
                days[d].append(c["t"])
        for d, ts in sorted(days.items()):
            left = [t for t in ts if not any(x["out"] and x["t"] > t and day_of(x["t"]) == d for x in l["calls"])]
            if left:
                back = min((x["t"] for x in l["calls"] if x["out"] and left[0] < x["t"] <= cut), default=None)
                out.append({"lead": l, "day": d, "times": left, "back": back})
    return sorted(out, key=lambda x: (x["lead"]["tl"], x["lead"]["caller"], x["day"]))


def late(a: datetime, b: datetime | None, cut: datetime) -> str:
    """When ``b`` came after ``a``, in words."""
    if not b:
        return f"Not yet (data of {cut.astimezone(IST):%a %d %b %H:%M})"
    days = (day_of(b) - day_of(a)).days
    gap = f"{round((b - a).total_seconds() / 3600)} h later" if not days else "next day" if days == 1 else f"{days} days later"
    return f"{b.astimezone(IST):%a %d %b %H:%M} ({gap})"


# -- report card ----------------------------------------------------------------------------------------------------------
CARD_ORDER = ("days", "list", "fu", "ret", "effort", "talks", "d48")
FOCUS = {"days": "Call on every working day", "list": "Dial the priority list first, every day",
         "fu": "Call back at the time promised", "ret": "Return leads' calls within the hour",
         "effort": "Raise daily dials", "talks": "Turn pick-ups into 2-minute talks", "d48": "Real talk with each new lead within 48 h"}


def mark(value: float, good: float, ok: float) -> str:
    return "Good" if value >= good else "OK" if value >= ok else "Poor"


def grade(marks: dict[str, str]) -> str:
    """A: every graded area Good; B: none Poor; C: one Poor; D: two or more Poor."""
    poor = sum(m == "Poor" for m in marks.values())
    return "D" if poor >= 2 else "C" if poor else "A" if all(m == "Good" for m in marks.values()) else "B"


def focus(marks: dict[str, str]) -> str:
    for level in ("Poor", "OK"):
        if k := next((k for k in CARD_ORDER if marks.get(k) == level), None):
            return FOCUS[k]
    return "Keep it up"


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
        if off_day_follow_ups(self.leads, self.days, self.team_days, self.cut):
            self.daily = {d: review.day_stats(self.leads, d) for d in self.days}
        self.week = period_stats(self.leads, self.days[0], last, self.leave)
        for c, n in self.off_day_returned(self.leads).items():
            self.week[c]["returned"] += n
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
        # heads: bootcamp and community collections, each with the pool or community sheet's money
        pool_now = os.path.join(run_dir, "bootcamp_pool.xlsx")
        prev_month = (self.month - timedelta(days=1)).replace(day=1)
        boot_now = sheet_rows(pool_now, f"{self.month:%B %Y}", side) + sheet_rows(pool_now, f"{prev_month:%B %Y}", side)
        boot_start = sheet_rows(pool_start, None, side) if pool_start and os.path.exists(pool_start) else []
        comm_path = os.path.join(run_dir, "community", "community.xlsx")
        comm_start_path = os.path.join(os.path.dirname(pool_start or ""), "community", "community.xlsx")
        comm_now, comm_start = community_rows(comm_path, side), community_rows(comm_start_path, side)
        key = f"{self.month:%Y-%m}"
        self.month_rows = {HEADS[0]: [r for r in boot_now if r["month"] == key], HEADS[1]: [r for r in comm_now if r["month"] == key]}
        self.head_week = {HEADS[0]: sheet_week(boot_now, boot_start) if boot_start else {},
                          HEADS[1]: sheet_week(comm_now, comm_start) if comm_start else {}}
        self.has_comm = bool(comm_now)
        who = lambda owner: next((c for c in self.callers if same_person(c, owner or "")), OTHERS)
        self.by_caller: dict[str, Counter] = defaultdict(Counter)
        self.month_by_caller: dict[str, Counter] = defaultdict(Counter)
        for h in HEADS:
            for owner, cnt in self.head_week[h].items():
                self.by_caller[who(owner)].update(cnt)
            for r in self.month_rows[h]:
                if m := mode_of(r["status"], r.get("payment_mode")):
                    self.month_by_caller[who(r["owner"])][m] += 1
        self.missed_fu = missed_follow_ups(self.leads, self.days[0], last, self.leave, self.cut)
        self.unreturned = [x for x in unreturned_calls(self.leads, self.days[0], last, self.leave, self.cut) if not self.next_day_back(x)]
        self.now_plan = list_entries(os.path.join(plans_dir, f"plan_{last + timedelta(days=1)}.json"), side)

    def next_day_back(self, x: dict) -> bool:
        """A lead's call on a day the team did not work, returned on the next day it worked."""
        nxt = min((t for t in self.team_days if t > x["day"]), default=None)
        return x["day"] not in self.team_days and bool(nxt and x["back"] and day_of(x["back"]) == nxt)

    def off_day_returned(self, leads: list[dict]) -> Counter:
        """caller -> leads' calls on days off returned on the next working day (counted as returned)."""
        out = Counter()
        for x in unreturned_calls(leads, self.days[0], self.last, self.leave, self.cut):
            if self.next_day_back(x):
                out[x["lead"]["caller"]] += len(x["times"])
        return out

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
        wk = sum(self.week.values(), Counter())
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
                 (f"{wk['returned']} of {wk['missed']} leads' calls returned", f"Calls from leads that nobody answered, called back the same "
                  f"day. 48-hour clock: {t['d48_met']} of {t['d48_due']} new leads had a real talk in time.")]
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
                f, n, mo = self.follow.get(c, Counter()), self.named.get(c, Counter()), self.by_caller.get(c, Counter())
                result.append("<tr>" + "".join(f'<td class="{k}">{v}</td>' for k, v in [
                    ("", f"<b>{e(c)}</b>"),
                    ("n", f"{f['dialled']} of {f['listed']} ({pct(f['dialled'], f['listed'])}%)" if f["listed"] else "—"),
                    ("n", f"{f['reached']}" if f["listed"] else "—"),
                    ("n", f"{n['dialled']} of {n['named']}" if n["named"] else "—"),
                    ("n", f"{m48} of {d48}" if d48 else "—"), ("n", str(self.enrolled.get(c, 0))),
                    ("n", str(mo["recovered"]) if self.money["has_start"] else "—"),
                    ("n", lakh(mo["cash"]) if self.money["has_start"] else "—")]) + "</tr>")
        others = self.by_caller.get(OTHERS)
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
                        ("Enrolled (LeadSquared)", "9%"), ("Recovered (both sheets)", "10%"), ("Money received (both sheets)", "12%")])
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

    # -- heads, payment modes, lead lists, report card --------------------------------------------------------------------
    def status_now(self, l: dict) -> str:
        if l["enrolled"]:
            return "Paid / enrolled"
        if l["dropped"]:
            return "Dropped"
        v = self.now_plan.get(l["lead_id"])
        return STATUS.get(v["status"], v["status"]) if v else "Not on today's list"

    def heads(self) -> str:
        rows = []
        for h in HEADS:
            ls = [l for l in self.leads if bool(l.get("community")) == (h == HEADS[1])]
            st = sum(period_stats(ls, self.days[0], self.last, self.leave).values(), Counter())
            st["returned"] += sum(self.off_day_returned(ls).values())
            wk = sum(self.head_week[h].values(), Counter())
            mr = self.month_rows[h]
            rec = sum(1 for r in mr if (r["status"] or "").strip().lower() in RECOVERED)
            pending = sum(r["balance"] or 0 for r in mr if (r["status"] or "").strip().lower() not in RECOVERED + ("drop",))
            enr = sum(1 for l in ls if l.get("enrolled_at") and self.days[0] <= day_of(l["enrolled_at"]) <= self.last)
            has_week = bool(self.head_week[h]) or (h == HEADS[0] and self.money["has_start"])
            rows.append([f"<b>{e(h)}</b>", str(sum(1 for l in ls if not l["enrolled"] and not l["dropped"])), str(st["dials"]), str(st["real"]),
                         f"{st['fu_kept']} of {st['fu_due']}", f"{st['returned']} of {st['missed']}", str(enr),
                         str(wk["recovered"]) if has_week else "—", lakh(wk["cash"]) if has_week else "—",
                         f"{rec} of {len(mr)} ({pct(rec, len(mr))}%)" if mr else "—", lakh(pending) if mr else "—"])
        rows.append(("grp", "Fresh leads: not in this sample yet; to be added once it is agreed which leads count as fresh."))
        return (f"<h2>Each head this week</h2>"
                + table([("Head", "14%"), ("Open leads now", "7%"), ("Dials", "7%"), ("Real talks", "7%"), ("Follow-ups kept", "9%"),
                         ("Leads' calls returned same day", "10%"), ("Enrolled (LeadSquared)", "8%"), ("Newly recovered", "8%"),
                         ("Money received", "9%"), (f"{self.month:%B} recovery", "12%"), ("Still due", "9%")], rows, {i: "n" for i in range(1, 11)})
                + f'<p class="muted">Calls and follow-ups from LeadSquared for the week. Newly recovered and money received: between the sheets '
                  f'downloaded at the start of the week and now. {self.month:%B} recovery and still due: {self.month:%B}\'s bootcamps (pool '
                  f'sheet MIS month) and {self.month:%B}\'s community bookings (community sheet).</p>')

    def modes(self) -> str:
        cols, fins = [], Counter()
        for h in HEADS:
            n, amt, fin = month_modes(self.month_rows[h])
            cols.append((n, amt))
            fins.update(fin)
        wk = Counter()
        for h in HEADS:
            for cnt in self.head_week[h].values():
                wk.update({m: cnt[m] for m in MODES})
        rows = []
        for m in MODES:
            if not any(n[m] for n, _ in cols) and not wk[m]:
                continue
            tot = sum(n[m] for n, _ in cols)
            rows.append([f"<b>{e(m)}</b>"] + [f"{n[m]} · {lakh(a[m])}" for n, a in cols] + [str(tot), str(wk[m])])
        totals = [sum(n.values()) for n, _ in cols]
        rows.append(["<b>All recovered</b>"] + [f"<b>{sum(n.values())} · {lakh(sum(a.values()))}</b>" for n, a in cols]
                    + [f"<b>{sum(totals)}</b>", f"<b>{sum(wk.values())}</b>"])
        emi = ", ".join(f"{f} {k}" for f, k in fins.most_common() if f.lower() in EMI_PARTNERS)
        loan = ", ".join(f"{f} {k}" for f, k in fins.most_common() if f.lower() not in EMI_PARTNERS)
        per = []
        for c in self.callers + [OTHERS]:
            mc = self.month_by_caller.get(c)
            if mc:
                per.append([e(c)] + [str(mc[m]) if mc[m] else "—" for m in MODES[:4]] + [f"<b>{sum(mc.values())}</b>"])
        return ("<h2>How recovered leads paid</h2>"
                + table([("Mode", "18%"), (f"Bootcamps of {self.month:%B}: leads · received", "24%"),
                         (f"Community, {self.month:%B} bookings: leads · received", "24%"), ("Both: leads", "12%"),
                         ("Of them recovered this week", "22%")], rows, {i: "n" for i in range(1, 5)})
                + f'<p class="muted">EMI: disbursed through {e(emi) or "—"}. Loan: disbursed through {e(loan) or "—"}. Instalments: '
                  "LawSikho's own part payments. Received: the rupees received on those leads so far (booking fee included). "
                  "The sheets mark EMI and loans alike as disbursed; EMI here means PayU and Shopse (card and cardless EMI).</p>"
                + f"<h2>Recovered in {self.month:%B} by payment mode, per caller</h2>"
                + table([("Caller", "34%")] + [(m, "12%") for m in MODES[:4]] + [("All", "18%")], per, {i: "n" for i in range(1, 6)}))

    def lead_lists(self) -> str:
        fu_rows, prev = [], None
        for x in self.missed_fu:
            l = x["lead"]
            if l["caller"] != prev:
                prev = l["caller"]
                mine = [y for y in self.missed_fu if y["lead"]["caller"] == prev]
                none = sum(1 for y in mine if not y["that_day"])
                fu_rows.append(("grp", f"{prev} (TL {l['tl']}): {none} not called that day, {len(mine) - none} called that day "
                                       "but not at the saved time"))
            what = (f"<b>Not called that day.</b> Next call: {e(late(x['due'], x['next'], self.cut))}" if not x["that_day"] else
                    "Called that day at " + ", ".join(f"{t.astimezone(IST):%H:%M}" for t in x["that_day"]) + ", not at the saved time")
            note = re.sub(r"\s+", " ", x["note"]).strip()
            note = note if len(note) <= 140 else note[:137].rsplit(" ", 1)[0] + "…"
            set_how = ("Saved in LeadSquared" if x["source"] == "lsq" else "Agreed on a call or in a Note (reader's note)") + (
                f'<br><span class="muted">“{e(note)}”</span>' if note else "")
            fu_rows.append([f"{x['due'].astimezone(IST):%a %d %b %H:%M}", f"<b>{e(l['name'])}</b><br>{e(l.get('label') or l['bootcamp'])}",
                            set_how, what, e(self.status_now(l))])
        fu_none = sum(1 for x in self.missed_fu if not x["that_day"])
        ret_rows, prev = [], None
        for x in self.unreturned:
            l = x["lead"]
            if l["caller"] != prev:
                prev = l["caller"]
                k = sum(len(y["times"]) for y in self.unreturned if y["lead"]["caller"] == prev)
                ret_rows.append(("grp", f"{prev} (TL {l['tl']}) — {k} calls not returned the same day"))
            times = ", ".join(f"{t.astimezone(IST):%H:%M}" for t in x["times"])
            ret_rows.append([f"{x['day']:%a %d %b} at {times}", f"<b>{e(l['name'])}</b><br>{e(l.get('label') or l['bootcamp'])}",
                             e(late(x["times"][0], x["back"], self.cut)), e(self.status_now(l))])
        n_ret = sum(len(x["times"]) for x in self.unreturned)
        return ('<div class="page lead">'
                + f"<h2>Follow-ups missed: {len(self.missed_fu)} ({fu_none} not called that day, {len(self.missed_fu) - fu_none} "
                  "called that day but not at the saved time)</h2>"
                + '<p class="muted">A call-back saved in LeadSquared is kept when the lead is dialled from 15 minutes before to 2 hours after '
                  "its time (a time after 20:00 by a call the next day; one on a day the team did not work, by a call on its next working "
                  "day). A time agreed on a call or in a Note (read from the transcript; "
                  "11:00 when only the day was agreed) is kept by any call that day. Not held against the caller: a follow-up due on or "
                  "after the day the lead paid or was dropped, one replaced before its time by a newer call-back or a real talk, and one "
                  "with a Note on the lead written that day. Next call: the first call to the lead after the time, by anyone in the team. "
                  "Lead now: as on today's list.</p>"
                + (table([("Due", "11%"), ("Lead", "21%"), ("Time set, with the comment written then", "30%"), ("What happened", "24%"),
                          ("Lead now", "14%")], fu_rows)
                   if fu_rows else "<p>None missed this week.</p>")
                + "</div><div class=\"page lead\">"
                + f"<h2>Leads' calls not returned the same day: {n_ret} calls (leads, by caller)</h2>"
                + '<p class="muted">The lead called, nobody answered, and nobody from the team called the lead back that day (a call on '
                  "a day the team did not work counts as returned when called back on the next working day).</p>"
                + (table([("Lead called", "20%"), ("Lead", "34%"), ("First call back", "26%"), ("Lead now", "20%")], ret_rows)
                   if ret_rows else "<p>Every lead's call was returned the same day.</p>")
                + "</div>")

    def card_marks(self, c: str, med: dict) -> tuple[dict, dict]:
        """(area -> Good/OK/Poor, area -> value shown) for one caller; an area with too few cases is not graded."""
        s, nd = self.week[c], len(self.team_days)
        f, (m48, d48) = self.follow.get(c, Counter()), self.d48(c)
        on = nd - sum(on_leave(self.leave, c, d) for d in self.team_days)
        short = on - self.worked(c)
        marks, shown = {}, {}
        marks["days"], shown["days"] = ("Good" if short <= 0 else "OK" if short == 1 else "Poor"), f"{self.worked(c)} of {on}"
        per = (s["dials"] / s["days"], s["real"] / s["days"]) if s["days"] else (0, 0)
        for k, v, m in (("effort", per[0], med["dials"]), ("talks", per[1], med["real"])):
            if m:
                marks[k], shown[k] = mark(v / m, 1.0, LAG), f"{v:.0f}/day" if k == "effort" else f"{v:.1f}/day"
        for k, a, b, bar in (("list", f["dialled"], f["listed"], LIST_BAR), ("fu", s["fu_kept"], s["fu_due"], KEPT_BAR),
                             ("ret", s["returned"], s["missed"], RETURN_BAR), ("d48", m48, d48, 50)):
            if b >= 3:
                marks[k], shown[k] = mark(pct(a, b), 80, bar), f"{pct(a, b)}%"
        return marks, shown

    def report_card(self) -> str:
        active = [c for c in self.callers if self.week[c]["days"] and not self.dialer(c)]
        med = {"dials": statistics.median(self.week[c]["dials"] / self.week[c]["days"] for c in active) if active else 0,
               "real": statistics.median(self.week[c]["real"] / self.week[c]["days"] for c in active) if active else 0}
        cls = {"Good": "g", "OK": "o", "Poor": "p"}
        rows, tally = [], Counter()
        for tl in sorted({self.tl[c] for c in self.callers}):
            rows.append(("grp", f"TL {tl}"))
            for c in [c for c in self.callers if self.tl[c] == tl]:
                mo = self.by_caller.get(c, Counter())
                res = f"{mo['recovered']} · {lakh(mo['cash'])}" if self.money["has_start"] else "—"
                if self.dialer(c):
                    rows.append([f"<b>{e(c)}</b>"] + ["—"] * 7 + [res, "<b>—</b>", "Fix the dialer first"])
                    continue
                if not self.week[c]["dials"]:
                    rows.append([f"<b>{e(c)}</b>", '<span class="p">No calls</span>'] + ["—"] * 6 + [res, "<b>—</b>", "Ask why: no calls all week"])
                    continue
                marks, shown = self.card_marks(c, med)
                g = grade(marks)
                tally[g] += 1
                cell = lambda k: f'<span class="{cls[marks[k]]}">{e(shown[k])} · {marks[k]}</span>' if k in marks else "—"
                rows.append([f"<b>{e(c)}</b>"] + [cell(k) for k in ("days", "effort", "talks", "list", "fu", "ret", "d48")]
                            + [res, f'<b class="{ {"A": "g", "B": "g", "C": "o", "D": "p"}[g] }">{g}</b>', e(focus(marks))])
        summary = " · ".join(f"{g}: {tally[g]}" for g in "ABCD" if tally[g])
        return ('<div class="page"><h2>Report card</h2>'
                + f"<p>Grades this week: {summary}.</p>"
                + table([("Caller", "11%"), ("Days with 20+ dials", "8%"), ("Dials a day", "8%"), ("Real talks a day", "8%"),
                         ("Daily list dialled", "8%"), ("Follow-ups kept", "8%"), ("Calls returned same day", "8%"), ("48-hour clock", "8%"),
                         ("Recovered · received", "9%"), ("Grade", "5%"), ("Focus next week", "19%")], rows).replace("<table>", '<table class="card">', 1)
                + '<p class="muted">How each area is marked. Days: Good when every team day (leave left out) had 20+ dials, OK one short, Poor two '
                  "or more. Dials and real talks a day: Good at or above the team's middle caller, OK from 70%, Poor below 70% (the lagging "
                  f"rule). Daily list: Good from 80%, OK from {LIST_BAR}%, Poor below. Follow-ups kept, calls returned and the 48-hour clock: "
                  f"Good from 80%, OK from {KEPT_BAR}%, Poor below; not marked with fewer than 3 cases. Grade A: every area Good; B: none Poor; "
                  "C: one Poor; D: two or more Poor. Money is shown, not graded (the sheets credit some leads to team leaders). These "
                  "marks use the bars of this report; they are not targets set by management.</p></div>")

    def notes(self) -> str:
        out = [f"Calls, follow-ups and enrolments: LeadSquared, read {self.cut.astimezone(IST):%a %d %b %H:%M} IST; calls to the team's "
               "collection leads only (bootcamp and community), as in the daily reports.",
               "This week's daily reports from Tue 15 Dec to Fri 18 Dec left out the 5 Dec and 12 Dec bootcamp leads (a fault in "
               "reading the December folder, fixed on 18 Dec). Their calls are counted here; they were not on those days' lists."]
        if self.gone:
            out.append(f"{self.gone} lead-days on the lists are of leads no longer with the team (moved to another owner since) and "
                       "are left out of list follow-through.")
        if self.money["has_start"]:
            out.append(f"Money: pool sheet downloads of {self.money['read_start']:%a %d %b %H:%M} and {self.money['read_now']:%a %d %b %H:%M} IST; "
                       "recovered means paid in full, on instalments or loan disbursed, as the sheet's MIS counts it.")
        out.append("Community money: the community sheet downloaded with each run, compared the same way"
                   + ("." if self.head_week[HEADS[1]] else "; no start-of-week download, so this week's community money is not shown."))
        out.append("Fresh leads are not in this sample yet: the head will be added once it is agreed which leads count as fresh.")
        return '<h2>About the numbers</h2><ul class="notes">' + "".join(f"<li>{e(x)}</li>" for x in out) + "</ul>"

    def html(self) -> str:
        band = (f'<div class="band"><small>Weekly review · {e(TEAM_ADS[self.side])}</small><h1>{self.days[0]:%a %d %b} to '
                f'{self.last:%a %d %b %Y}</h1><p>How the team did, how each caller performed, and how closely each caller followed '
                "the daily report; the leads behind missed follow-ups and unreturned calls; a report card at the end.</p></div>")
        p1 = '<div class="page">' + band + self.glance() + self.actions() + self.by_day() + "</div>"
        p2 = '<div class="page">' + self.heads() + self.modes() + "</div>"
        p3 = '<div class="page">' + self.caller_tables() + "</div>"
        p4 = '<div class="page">' + self.adherence() + self.notes() + "</div>"
        return (f'<!doctype html><html><head><meta charset="utf-8"><title>{e(self.team)} weekly review</title>'
                f"<style>{CSS}{EXTRA_CSS}{MGMT_CSS}{WEEK_CSS}</style></head><body>{p1}{p2}{p3}{p4}{self.lead_lists()}{self.report_card()}</body></html>")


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
