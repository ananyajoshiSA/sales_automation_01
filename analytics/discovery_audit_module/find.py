"""Which leads to audit for a day, and which of their calls.

LeadSquared has no company-wide list of stage changes (the bulk stage-change read returns no rows) and about
5,000 leads sit in "Discovery Call Done" at any time, so the day's leads are found from the day's calls:

1. every call on day D and on D-1 (bulk read, both directions), keeping leads with an answered call of 30+ s;
2. leads now in Discovery Call Done or a later pipeline stage and edited since D (lead search);
3. the stage history of the leads in both lists, keeping those changed to Discovery Call Done on D (IST).

The calls audited are the lead's calls on D up to the moment the stage changed (a call in progress at that moment
counts), by the counsellor who tagged the lead, read together as one conversation (a dropped call and the redial, or a
short call that finishes what a longer one started). The tagger is the person LeadSquared names on the stage change.
Most changes are recorded as "System": the counsellor submitted the dynamic form and automation 492 moved the stage a
few seconds later. The form record itself names no one, but the same submission writes an "Initial Enquiry
Conversation" activity (event 103) whose CreatedByName is the counsellor, so that name is the tagger then. The tagger's
calls are scored when they had a conversation with the lead before the change; otherwise (a team leader's batch move,
or no form record) the caller of the last conversation before the change. Another counsellor's calls that day are
context only, never scored. Calls after the change are follow-ups and are never read. The discovery call and the stage
change happen on the same day, so a lead with no conversation before the change that day is not scored: it is listed
as "moved without a call", with its last real call before the change (D or D-1) and its first one after it.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from typing import Callable

from integrations.leadsquared import PHONE_INBOUND, PHONE_OUTBOUND, LeadSquaredClient, parse_phone_call
from integrations.timeutil import IST, ist_day_start, utc

STAGE = "Discovery Call Done"
STAGE_CHANGE = 3002
FORM_EVENT = 103        # "Initial Enquiry Conversation": written by the dynamic form whose submission moves the stage
FORM_SECS = 120         # the form record is logged this close before the move (6-10 s in Nov 2026)
# A lead moved on the same evening is still found: search these stages as well.
LATER_STAGES = ("Roadmap Done", "Roadmap\xa0Done", "Counselled lead", "Follow Up For Closure", "May buy later",
                "Opportunity Created", "Course Enrolled", "Booking fees received", "Booking Fees Received")
LEAD_COLUMNS = ["ProspectID", "FirstName", "LastName", "Phone", "Mobile", "ModifiedOn", "OwnerIdName",
                "mx_Enquired_Course", "ProspectStage"]
MIN_CONVERSATION_SECS = 30   # an answered call shorter than this holds no discovery conversation


def day_window(day: str) -> tuple[datetime, datetime]:
    d0 = ist_day_start(day)
    return d0, d0 + timedelta(days=1)


def prev_day(day: str) -> str:
    return (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")


def _data(a: dict) -> dict:
    d = a.get("Data")
    if isinstance(d, list):
        return {x.get("Key"): x.get("Value") for x in d if isinstance(x, dict)}
    return d if isinstance(d, dict) else {}


def stage_changes_to(history: list[dict], stage: str = STAGE) -> list[datetime]:
    """UTC times the lead moved into ``stage``, oldest first (stage-change activities, any order)."""
    out = []
    for a in history or []:
        d = _data(a)
        cur = (d.get("CurrentStage") or "").replace("\xa0", " ").strip()
        t = utc(a.get("CreatedOn"))
        if t and cur.lower() == stage.lower():
            out.append(t)
    return sorted(out)


def _person(name: str | None) -> str | None:
    name = (name or "").strip()
    return name if name and name.casefold() != "system" else None


def mover(history: list[dict], t: datetime, stage: str = STAGE) -> str | None:
    """The person LeadSquared names on the move into ``stage`` at ``t``; None when it says "System" (a form's automation)."""
    for a in history or []:
        d = _data(a)
        if utc(a.get("CreatedOn")) == t and (d.get("CurrentStage") or "").replace("\xa0", " ").strip().lower() == stage.lower():
            return _person(d.get("CreatedBy"))
    return None


def form_submitter(history: list[dict], t: datetime) -> str | None:
    """Who submitted the dynamic form behind a "System" move at ``t``: the CreatedByName of its "Initial Enquiry
    Conversation" record (event 103), the one nearest before ``t`` within FORM_SECS (or up to 5 s after, for clock skew)."""
    near = [(abs((t - ta).total_seconds()), a) for a in history or []
            if a.get("EventCode") == FORM_EVENT and (ta := utc(a.get("CreatedOn"))) and -5 <= (t - ta).total_seconds() <= FORM_SECS]
    return _person(_data(min(near, key=lambda x: x[0])[1]).get("CreatedByName")) if near else None


def tagged_by(history: list[dict], t: datetime, stage: str = STAGE) -> str | None:
    """The counsellor who tagged the lead at ``t``: the person named on the move, else the form's submitter.

    ``history`` holds the lead's stage changes plus, for "System" moves, its form records (``fetch_forms``)."""
    return mover(history, t, stage) or form_submitter(history, t)


def _same(a: str | None, b: str | None) -> bool:
    return bool(a and b) and a.strip().casefold() == b.strip().casefold()


def primary_caller(tagger: str | None, calls: list[dict], counts: Callable[[dict], bool]) -> str | None:
    """The counsellor whose calls are scored: the one who tagged the lead, when they had a call that ``counts`` (a real
    conversation) before the move; otherwise the caller of the last such call. None when there is no such call.

    The counsellor makes the call and tags the lead. When the tagger had no such call (a team leader's batch move, or
    no form record behind a "System" move), the last real conversation stands in for them."""
    real = [c for c in calls if counts(c) and c.get("caller")]
    if any(_same(c.get("caller"), tagger) for c in real):
        return next(c.get("caller") for c in real if _same(c.get("caller"), tagger))
    return real[-1].get("caller") if real else None


def by_counsellor(calls: list[dict], who: str | None) -> tuple[list[dict], list[dict]]:
    """(the primary counsellor's calls, other counsellors' calls). A call with no caller logged stays with the primary."""
    if not who:
        return calls, []
    mine = [c for c in calls if not c.get("caller") or _same(c.get("caller"), who)]
    return mine, [c for c in calls if c not in mine]


def changed_on(history: list[dict], day: str, stage: str = STAGE) -> datetime | None:
    """The first move into ``stage`` during IST ``day``, or None."""
    d0, d1 = day_window(day)
    return next((t for t in stage_changes_to(history, stage) if d0 <= t < d1), None)


def flatten_lead_call(a: dict, event: int) -> dict:
    """A call from the per-lead activity read: its fields sit under ``ActivityFields``."""
    f = {k: v for k, v in (a.get("ActivityFields") or {}).items() if k not in ("CreatedOn", "ModifiedOn")}
    return parse_phone_call({**a, **f, "ActivityEvent": event, "ProspectActivityId": a.get("Id")})


def is_conversation(call: dict) -> bool:
    return (call.get("status") == "Answered") and (call.get("duration") or 0) >= MIN_CONVERSATION_SECS


def calls_for(lead_id: str, calls: list[dict], day: str) -> list[dict]:
    d0, d1 = day_window(day)
    out = [c for c in calls if c.get("lead_id") == lead_id and (t := utc(c.get("start_utc"))) and d0 <= t < d1]
    return sorted(out, key=lambda c: c["start_utc"])


def _brief(c: dict | None) -> dict | None:
    return c and {k: c.get(k) for k in ("start_utc", "caller", "duration", "status")}


def pick(lead: dict, history: list[dict], calls: list[dict], day: str) -> dict | None:
    """The audit entry for a lead changed to Discovery Call Done on ``day``, or None if it wasn't."""
    t = changed_on(history, day)
    if not t:
        return None
    lid = lead["ProspectID"]
    today = calls_for(lid, calls, day)
    own = [c for c in today if utc(c["start_utc"]) < t]
    who = primary_caller(tagged_by(history, t), own, is_conversation)
    mine, others = by_counsellor(own, who)
    others = [c for c in others if is_conversation(c)]
    note = ""
    if others:
        names = ", ".join(dict.fromkeys(c.get("caller") for c in others))
        note = f"Calls by another counsellor that day ({names}) are context only; {who}'s calls are scored"
    entry = {"lead": lead, "stage_changed_utc": t.strftime("%Y-%m-%d %H:%M:%S"), "calls_day": day, "calls": mine,
             "other_calls": others, "primary_caller": who, "note": note}
    if not any(is_conversation(c) for c in own):
        earlier = [c for c in calls_for(lid, calls, prev_day(day)) + own if is_conversation(c)]
        later = [c for c in today if utc(c["start_utc"]) >= t and is_conversation(c)]
        hint = next((c.get("caller") for c in (earlier[-1:] + later[:1] + today) if c.get("caller")), None)
        entry.update(moved_without_call=True, last_call_before=_brief(earlier[-1] if earlier else None),
                     first_call_after=_brief(later[0] if later else None), caller_hint=hint)
    return entry


# ------------------------------------------------------------------ LeadSquared reads (read-only)


def fetch_calls(c: LeadSquaredClient, day: str, path: str) -> list[dict]:
    """Every call that started on IST ``day``, cached in ``path``."""
    if os.path.exists(path):
        return json.load(open(path))
    d0, d1 = day_window(day)
    rows = []
    for ev in (PHONE_OUTBOUND, PHONE_INBOUND):
        rows.extend(parse_phone_call({**a, "ActivityEvent": ev}) for a in c.iter_activities_started(ev, d0, d1 - timedelta(seconds=1)))
    json.dump(rows, open(path, "w"))
    return rows


def fetch_candidates(c: LeadSquaredClient, day: str, path: str) -> dict[str, dict]:
    """Leads now in Discovery Call Done or a later stage, edited since the start of ``day``."""
    if os.path.exists(path):
        return json.load(open(path))
    d0, _ = day_window(day)
    out: dict[str, dict] = {}
    for stage in (STAGE, *LATER_STAGES):
        for l in c.iter_leads("ProspectStage", stage, columns=LEAD_COLUMNS, sort_by="ModifiedOn", page_size=1000):
            m = utc(l.get("ModifiedOn"))
            if m and m < d0:
                break
            out[l["ProspectID"]] = l
    json.dump(out, open(path, "w"))
    return out


def fetch_histories(c: LeadSquaredClient | None, lead_ids: list[str], path: str, workers: int = 2,
                    event: int = STAGE_CHANGE) -> dict[str, list[dict]]:
    """Stage-change history (or another ``event``) per lead, two reads at a time (the gate's limit); saved as it goes
    so a stopped run resumes."""
    from concurrent.futures import ThreadPoolExecutor
    hist = json.load(open(path)) if os.path.exists(path) else {}
    todo = [x for x in lead_ids if x not in hist]
    clients = [LeadSquaredClient() for _ in range(workers)] if c is None or workers > 1 else [c]

    def read(i_lid: tuple[int, str]) -> tuple[str, list[dict]]:
        i, lid = i_lid
        r = clients[i % len(clients)].get_lead_activities(lid, activity_event=event, row_count=50) or {}
        return lid, r.get("ProspectActivities") or []

    with ThreadPoolExecutor(len(clients)) as pool:
        for n, (lid, h) in enumerate(pool.map(read, enumerate(todo)), 1):
            hist[lid] = h
            if n % 50 == 0:
                json.dump(hist, open(path, "w"))
                print(f"activity {event} reads: {n} of {len(todo)}", file=sys.stderr, flush=True)
    json.dump(hist, open(path, "w"))
    return hist


def fetch_forms(c: LeadSquaredClient | None, moves: dict[str, datetime], hist: dict[str, list[dict]], path: str,
                stage: str = STAGE) -> dict[str, list[dict]]:
    """Each lead's stage history plus, when its move at ``moves[lead]`` is recorded as "System", its form records
    (event 103), so ``tagged_by`` can name the form's submitter. One extra read per such lead, cached in ``path``."""
    todo = [lid for lid, t in moves.items() if not mover(hist.get(lid) or [], t, stage)]
    forms = fetch_histories(c, todo, path, event=FORM_EVENT) if todo else {}
    return {lid: (hist.get(lid) or []) + forms.get(lid, []) for lid in hist}


def find(day: str, out_dir: str, client: LeadSquaredClient | None = None) -> list[dict]:
    """The day's audit entries (also written to out_dir/leads.json)."""
    c = client or LeadSquaredClient()
    os.makedirs(out_dir, exist_ok=True)
    calls = fetch_calls(c, day, f"{out_dir}/calls_{day}.json") + fetch_calls(c, prev_day(day), f"{out_dir}/calls_{prev_day(day)}.json")
    cands = fetch_candidates(c, day, f"{out_dir}/candidates.json")
    # Only leads with a conversation on the day or the day before can have had a discovery call to audit.
    called = {x["lead_id"] for x in calls if x.get("lead_id") and is_conversation(x)}
    ids = sorted(called & set(cands))
    print(f"{len(calls)} calls on {prev_day(day)}–{day}; {len(cands)} leads in the stage or later, edited since {day}; "
          f"{len(ids)} in both: reading their stage history", file=sys.stderr, flush=True)
    hist = fetch_histories(c, ids, f"{out_dir}/histories.json")
    moves = {lid: t for lid in ids if (t := changed_on(hist.get(lid) or [], day))}
    hist = fetch_forms(c, moves, hist, f"{out_dir}/forms.json")
    entries = [e for lid in ids if (e := pick(cands[lid], hist.get(lid) or [], calls, day))]
    json.dump(entries, open(f"{out_dir}/leads.json", "w"), indent=1)
    print(f"{len(entries)} leads moved to {STAGE} on {day}", file=sys.stderr)
    return entries


def ist_hm(s: str | None) -> str:
    t = utc(s)
    return t.astimezone(IST).strftime("%H:%M") if t else ""
