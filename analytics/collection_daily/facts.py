"""What LeadSquared alone says about each November bootcamp collection lead, as of a cut-off: the facts behind the
morning list and the evening update. Judgement (status, objection, payment mode and timeline) comes from the
graders' file, not from here.

Rules agreed with the user (17 Nov 2026):
- **Allocation** is when the lead reaches the caller's bucket: the last LeadSquared owner change to that caller (so the
  clock restarts if a lead is ever moved), or the cycle's assignment when there is none.
- **48 hours**: a lead allocated on day D needs one substantial conversation by the end of the calling day (20:00 IST)
  on D+2. A pick-up of any length is tracked too.
- **Substantial conversation**: an answered call of 2 minutes or more.
- **Enrolled** also when a Note on the Notes tab says the loan is done (the user's rule, 19 Nov 2026), from when it was
  written; stage comments and activity notes are read by ``analytics.collection_cycle``.
- **Community leads** (added 21 Nov 2026): a run folder with ``community/`` (``scripts.fetch_collections`` plus
  ``hist.jsonl`` for the leads in ``community/ids.json``) adds the Community Webinar Collection Sheet's leads of the
  booking months in ``community/months.json`` (``analytics.community_cycle``), counted from each lead's booking date.
  Their name carries "(Community)" so every list and page shows it (the user's rule).
- **Follow-up**: a call-back time saved in a disposition form within 30 minutes after an answered call (a "call back
  now" default, due within 15 minutes of the form, is not one); graders add times agreed in transcripts and Notes.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import date, datetime, timedelta

from analytics.bootcamp_collections import _data, parse_tag
from analytics.collection_cycle import cycle_leads, loan_done_at, says_loan_done, state
from analytics.collection_scorecard import hierarchy, load
from integrations.timeutil import IST, utc

SIDES = ("Mayur", "Puja / Anmol")
REAL_SECS = 120
DAY_END = 20  # end of the calling day, IST
FORM_AFTER_CALL = timedelta(minutes=30)
NOT_A_SCHEDULE = timedelta(minutes=15)
KEPT_WITHIN = timedelta(hours=2)


def weekends(run_dir: str) -> list[tuple[str, str]]:
    """(data dir, bootcamp day) for each weekend folder of a run (w1, w2, ...), from each folder's meta."""
    out = []
    for name in sorted(os.listdir(run_dir)):
        d = os.path.join(run_dir, name)
        if name.startswith("w") and os.path.exists(os.path.join(d, "meta.json")):
            meta = json.load(open(os.path.join(d, "meta.json")))
            # a month's folder holds every bootcamp day tagged in that month: one entry per day (15 Dec 2026: the
            # December folder gained the 12 Dec bootcamps and, read as one day only, was dropped with the 5 Dec leads)
            days = {parse_tag(t)[1] for t in meta.get("bootcamps") or []}
            if "" in days:  # a tag with no readable date would drop its leads unseen: stop instead
                raise SystemExit(f"{d}: a bootcamp tag without a readable date: "
                                 + ", ".join(t for t in meta["bootcamps"] if not parse_tag(t)[1]))
            out += [(d, day) for day in sorted(days)]
    return out


POOL_MONTHS = "pool_months.json"


def pool_months(run_dir: str) -> dict[str, str]:
    """Bootcamp start day ("2026-11-28") -> the month the pool sheet files it under ("2026-12"), from the run's
    ``bootcamp_pool.xlsx`` (kept in ``pool_months.json`` beside it). The sheet files a month's last bootcamps under the
    next month (24 and 31 Oct under November, 28 Nov under December), so a bootcamp's own month is not its month."""
    pool = os.path.join(run_dir, "bootcamp_pool.xlsx")
    if not os.path.exists(pool):
        return {}
    cache = os.path.join(run_dir, POOL_MONTHS)
    if os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(pool):
        return json.load(open(cache))
    from analytics.collections.sheets import read_bootcamp
    rows, _ = read_bootcamp(pool)
    votes: dict[str, Counter] = {}
    for r in rows:
        if r.get("start_date") and r["month"] != "unknown" and r["month"] <= f"{int(r['start_date'][:4]) + 1}":  # no mistyped years
            votes.setdefault(r["start_date"], Counter())[r["month"]] += 1
    out = {d: c.most_common(1)[0][0] for d, c in votes.items()}
    json.dump(out, open(cache, "w"), indent=1, sort_keys=True)
    return out


def month_of_bootcamp(day: str, months: dict[str, str]) -> str:
    """The pool sheet's month for a bootcamp day, or the day's own month while the sheet has not filed it."""
    return months.get(day) or day[:7]


def collection_month(run_dir: str) -> date:
    """The month whose bootcamps the run collects (first day): the pool sheet's month for the run's latest bootcamp.
    The report date's month is wrong after a month ends (on 1 Dec the 21 Nov bootcamps were still November's), and the
    bootcamp's own month is wrong for a month's last bootcamps (the user, 2 Dec 2026: the sheet's December MIS starts
    with the 28 Nov bootcamps, and the reports start from December, with November's open leads at the bottom)."""
    days = [d for _, d in weekends(run_dir)]
    if not days:
        return None
    m = month_of_bootcamp(max(days), pool_months(run_dir))
    return date(int(m[:4]), int(m[5:7]), 1)


def mark_months(leads: list[dict], run_dir: str) -> None:
    """Set each lead's ``month`` (bootcamp: the pool sheet's month; community: the booking month) and ``earlier``
    (a month before the run's collection month: listed after this month's leads, at the bottom of every report)."""
    months, cm = pool_months(run_dir), collection_month(run_dir)
    now = f"{cm:%Y-%m}" if cm else ""
    for l in leads:
        l["month"] = l["booked_on"].strftime("%Y-%m") if l.get("community") else month_of_bootcamp(l["bootcamp_day"], months)
        l["earlier"] = bool(now) and l["month"] < now


def read_at(run_dir: str) -> datetime:
    """When the run's LeadSquared data was read: the earliest weekend fetch, so nothing later is taken as missing."""
    times = [utc(json.load(open(os.path.join(d, "meta.json"))).get("fetched_at_utc")) for d, _ in weekends(run_dir)]
    return min(t for t in times if t)


def deadline_of(allocated: datetime) -> datetime:
    """20:00 IST two calendar days after the allocation day."""
    d = allocated.astimezone(IST).date() + timedelta(days=2)
    return datetime(d.year, d.month, d.day, DAY_END, tzinfo=IST)


def allocation(lead: dict, acts: list[dict], start: datetime) -> datetime:
    to_caller = [utc(a["CreatedOn"]) for a in acts if a.get("EventCode") == 3001 and utc(a.get("CreatedOn"))
                 and utc(a["CreatedOn"]) >= start and (_data(a).get("CurrentOwner") or "").strip() == lead["caller"]]
    return max(to_caller) if to_caller else lead["assigned"]


def follow_ups(lead: dict, cut: datetime) -> list[dict]:
    """Call-backs saved after an answered call, each with whether it was kept (a dial from 15 minutes before to 2 h after
    its time; for a time after the calling day, a dial the next day) and the comment written with it."""
    answered = [c["t"] for c in lead["calls"] if c["answered"] and c["t"] <= cut]
    dials = [c["t"] for c in lead["calls"] if c["out"] and c["t"] <= cut]
    out = []
    for f in lead["forms"]:
        if not f["due"] or f["t"] > cut or f["due"] - f["t"] <= NOT_A_SCHEDULE:
            continue
        if not any(timedelta(0) <= f["t"] - t <= FORM_AFTER_CALL for t in answered):
            continue
        kept = any(timedelta(minutes=-15) <= t - f["due"] <= KEPT_WITHIN for t in dials)
        by = f["due"] + KEPT_WITHIN
        local = f["due"].astimezone(IST)
        if local.hour >= DAY_END:  # a time after the calling day (e.g. 23:00) is kept by a call the next day
            nxt = local.date() + timedelta(days=1)
            kept = kept or any(t.astimezone(IST).date() == nxt for t in dials)
            by = datetime(nxt.year, nxt.month, nxt.day, DAY_END, tzinfo=IST)
        out.append({"set_at": f["t"], "due": f["due"], "kept": kept if by <= cut else None, "note": f.get("note") or ""})
    return out


def agreed_follow_ups(lead: dict, history: dict, cut: datetime) -> list[dict]:
    """Next call times agreed on a call or in a Note (the readers' ``followup_at``, one per grade) where LeadSquared has
    no call-back saved for that talk (the user, 27 Nov 2026: take the time from the transcript when LeadSquared lacks it).
    Each is set at the last answered call before the grade was made. It is kept by any dial on its day after that talk
    (the user, 18 Dec 2026: a lead dialled at 10:29 against an agreed "Friday" was shown as missed): a reader's time is
    often only the day, written as 11:00, so the 2-hour window of a saved call-back does not fit it."""
    saved = lead["follow_ups"]
    answered = [c["t"] for c in lead["calls"] if c["answered"] and c["t"] <= cut]
    dials = [c["t"] for c in lead["calls"] if c["out"] and c["t"] <= cut]
    out, seen = [], set()
    for day, g in sorted(history.items()):
        due = _ist_time(g.get("followup_at"))
        made = datetime.strptime(day, "%Y-%m-%d").replace(hour=9, tzinfo=IST)  # grades are made from the morning's data
        if not due or due in seen:
            continue
        talk = max((t for t in answered if t <= min(made, due, cut)), default=None)
        if not talk or due <= talk:
            continue
        if any(timedelta(0) <= f["set_at"] - talk <= FORM_AFTER_CALL or abs(f["due"] - due) <= KEPT_WITHIN for f in saved):
            continue  # LeadSquared already holds a call-back for this talk or this time
        seen.add(due)
        kept = any(t > talk and t.astimezone(IST).date() == due.date() for t in dials)
        day_end = due.replace(hour=DAY_END, minute=0)
        out.append({"set_at": talk, "due": due, "kept": True if kept else False if day_end <= cut else None, "source": "talk",
                    "note": g.get("next") or ""})
    return out


def follow_ups_counted(lead: dict, notes: list[dict]) -> list[dict]:
    """The follow-ups held against the caller (the user, 18 Dec 2026, on follow-ups shown as missed that LeadSquared's
    comments explain). Left out: one due on or after the day the lead paid or was lost, and one overtaken before its
    time by a newer call-back or a real talk (the newest plan replaces the older). Kept: one with a Note on the lead
    written on its day after it was set (contact on WhatsApp or another number does not show as a dial)."""
    done = [t for t in (lead.get("enrolled_at"), lead.get("lost_at")) if t]
    end = min(done).astimezone(IST).date() if done else None
    talks = [c["t"] for c in lead["calls"] if c["answered"] and c["dur"] >= REAL_SECS]
    noted = [t for n in notes or [] if (t := utc(n.get("t")))]
    out = []
    for f in lead["follow_ups"]:
        day = f["due"].astimezone(IST).date()
        before = f["due"] - timedelta(minutes=15)
        if end and day >= end:
            continue
        if any(f["set_at"] < g["set_at"] < before for g in lead["follow_ups"]) or any(f["set_at"] + timedelta(minutes=5) < t < before for t in talks):
            continue
        if f["kept"] is False and any(t > f["set_at"] and t.astimezone(IST).date() == day for t in noted):
            f = {**f, "kept": True, "by_note": True}
        out.append(f)
    return out


def _ist_time(s: str | None) -> datetime | None:
    try:
        return datetime.strptime((s or "")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    except ValueError:
        return None


def with_agreed(leads: list[dict], judgements: dict, cut: datetime) -> None:
    """Add the agreed follow-ups to each lead's ``follow_ups`` (LeadSquared's keep ``source`` "lsq")."""
    upto = cut.astimezone(IST).date().isoformat()
    for l in leads:
        for f in l["follow_ups"]:
            f.setdefault("source", "lsq")
        hist = {d: g for d, g in (judgements.get(l["lead_id"]) or {}).items() if d <= upto}
        if extra := agreed_follow_ups(l, hist, cut):
            l["follow_ups"] = sorted(l["follow_ups"] + extra, key=lambda f: f["due"])
            l["next_follow_up"] = max(l["follow_ups"], key=lambda f: f["set_at"])["due"]


def team_cover(leads: list[dict], cover: dict, cut: datetime) -> None:
    """While a team leader is away, their callers work under another TL (``{caller: {"tl", "from", "to"}}``); the
    caller's leads move to that TL and AD for the reports."""
    day = cut.astimezone(IST).date().isoformat()
    ad_of = {l["tl"]: l["ad"] for l in leads}
    for l in leads:
        c = cover.get(l["caller"]) if l.get("kind", "collection") == "collection" else None  # cover is for collection leads
        if c and c["from"] <= day <= c["to"]:
            l["tl"], l["ad"] = c["tl"], ad_of.get(c["tl"], l["ad"])


def lead_facts(lead: dict, acts: list[dict], start: datetime, cut: datetime) -> dict:
    s = state(lead, cut)
    alloc = allocation(lead, acts, start)
    since = [c for c in lead["calls"] if c["t"] <= cut and (c["t"] >= alloc or c.get("team"))]
    picked = [c["t"] for c in since if c["answered"]]
    real = [c["t"] for c in since if c["answered"] and c["dur"] >= REAL_SECS]
    dl = deadline_of(alloc)
    dials = [c for c in lead["calls"] if c["out"] and c["t"] <= cut]
    last_dial = dials[-1]["t"] if dials else None
    missed_in = [c["t"] for c in lead["calls"] if not c["out"] and not c["answered"] and c["t"] <= cut and (not last_dial or c["t"] > last_dial)]
    fu = follow_ups(lead, cut)
    return {"allocated": alloc, "deadline": dl, "first_pickup": picked[0] if picked else None,
            "first_real": real[0] if real else None, "met48": bool(real and real[0] <= dl),
            "due48": not real,  # still needs its substantial conversation (overdue when cut > deadline)
            "follow_ups": fu, "next_follow_up": max(fu, key=lambda x: x["set_at"])["due"] if fu else None,
            "unreturned_calls": missed_in, "dials": s["dials"], "dial_days": s["dial_days"], "real_talks": s["real_talks"],
            "last_real": s["last_real"], "last_dial": last_dial, "enrolled": s["enrolled"], "dropped": s["dropped"], "stage": s["stage"]}


def note_loan_done(notes: list[dict], cut: datetime) -> datetime | None:
    times = [utc(n["t"]) for n in notes if utc(n["t"]) and utc(n["t"]) <= cut and says_loan_done(n.get("text"))]
    return min(times) if times else None


COMMUNITY = "community"
COVER = "data/coll_daily/cover.json"
_HISTS: dict[str, dict] = {}


def hist_of(data_dir: str) -> dict:
    """lead_id -> activities for a weekend folder or the community folder (read once per process)."""
    if data_dir not in _HISTS:
        if os.path.exists(os.path.join(data_dir, "tagged_leads.json")):
            _HISTS[data_dir] = load(data_dir)[1]
        else:
            from analytics.community_cycle import load_hist
            _HISTS[data_dir] = load_hist(os.path.join(data_dir, "hist.jsonl"))
    return _HISTS[data_dir]


def community(run_dir: str, cut: datetime, notes: dict, member_groups: dict) -> list[dict]:
    """The community collection leads of the run's booking months (both teams), with their facts."""
    from analytics.community_cycle import community_leads, sheet_rows
    d = os.path.join(run_dir, COMMUNITY)
    if not os.path.exists(os.path.join(d, "hist.jsonl")):
        return []
    months = tuple(json.load(open(os.path.join(d, "months.json"))))
    rows, index = sheet_rows(d, months)
    hist, team, out = hist_of(d), hierarchy(member_groups), []
    for side in SIDES:
        got, _ = community_leads(rows, index, hist, member_groups, side, months)
        for l in got:
            if l["assigned"] > cut:
                continue
            start = datetime(l["booked_on"].year, l["booked_on"].month, l["booked_on"].day, tzinfo=IST)
            acts = sorted((a for a in hist.get(l["lead_id"]) or [] if utc(a.get("CreatedOn"))), key=lambda a: a["CreatedOn"])
            done = [t for t in (l["enrolled_at"], loan_done_at(acts, start), note_loan_done(notes.get(l["lead_id"], []), cut)) if t]
            l = {**l, "enrolled_at": min(done) if done else None, "name": f'{l["name"]} (Community)', "community": True,
                 "tag": (index.get(l["lead_id"]) or {}).get("mx_Bootcamp_collections")}
            out.append({**l, "side": side, "bootcamp_day": l["booked_on"].isoformat(), "data_dir": d, "team_of": team.get(l["caller"]),
                        **lead_facts(l, acts, start, cut)})
    return out


def collect(run_dir: str, cut: datetime, extras: bool = False) -> list[dict]:
    """Every collection lead of the run's weekends and community booking months (both teams) assigned by ``cut``; with
    ``extras``, also the chat/failed-payment and sales leads of ``analytics.collection_daily.extra`` (``kind`` set), which
    only the call lists, the graders and the reports' own sections for them read."""
    from analytics.collection_daily.timelines import load_notes  # timelines reads facts' output, not the other way
    notes = load_notes(run_dir)
    out = []
    loaded: dict[str, tuple] = {}
    for d, day in weekends(run_dir):
        leads, hist, meta = loaded.get(d) or loaded.setdefault(d, load(d))
        _HISTS[d] = hist
        groups = meta.get("member_groups") or {}
        team = hierarchy(groups)
        start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=IST)
        for side in SIDES:
            for l in cycle_leads(leads, hist, meta, day, side):
                if l["assigned"] > cut:
                    continue
                if (t := note_loan_done(notes.get(l["lead_id"], []), cut)) and not (l["enrolled_at"] and l["enrolled_at"] <= t):
                    l = {**l, "enrolled_at": t}
                acts = sorted((a for a in hist.get(l["lead_id"]) or [] if utc(a.get("CreatedOn"))), key=lambda a: a["CreatedOn"])
                out.append({**l, "side": side, "bootcamp_day": day, "data_dir": d, "team_of": team.get(l["caller"]),
                            **lead_facts(l, acts, start, cut)})
    out += community(run_dir, cut, notes, groups) if out else []
    # Mayur's team: enrolments from the team's live enrolment sheet when the run has it (the user, 26 Nov 2026)
    from analytics.collection_daily import enrolments
    if (pays := enrolments.load(run_dir)) is not None:
        enrolments.apply(out, pays, cut)
    mark_months(out, run_dir)
    if extras:
        from analytics.collection_daily.extra import collect as extra_leads
        cm = collection_month(run_dir)
        for l, acts, start in extra_leads(run_dir, cut):
            if l["assigned"] <= cut:
                out.append({**l, "team_of": None, "month": f"{cm:%Y-%m}" if cm else "", "earlier": False, **lead_facts(l, acts, start, cut)})
    jpath = os.path.join(run_dir, "judgements.json")
    with_agreed(out, json.load(open(jpath)) if os.path.exists(jpath) else {}, cut)
    for l in out:
        l["follow_ups"] = follow_ups_counted(l, notes.get(l["lead_id"]))
    if os.path.exists(COVER):  # git-ignored: who works under which TL while a TL is away
        team_cover(out, json.load(open(COVER)), cut)
    return out
