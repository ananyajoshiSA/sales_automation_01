"""Leads the daily reports carry besides bootcamp collections (the user, 9 Dec 2026), in the same shape as a collection
lead so the call lists, timelines and grades work on them unchanged:

- **Chat and failed-payment leads** (``kind`` "chatfail"): Anmol's team calls the bootcamps' chat leads and failed
  payments, listed in the chat/failed-payment sheet and marked ``chatfail`` in LeadSquared. They count from the
  sheet's date; enrolled when LeadSquared says Course Enrolled or the sheet says Recovered, dropped on a lost stage or
  the sheet's Drop.
- **Sales leads** (``kind`` "sales"): the calling team (LeadSquared group "ID ANMOL") on Independent Director course
  leads only (the team sells that course alone; its leads of other courses are counted in a note, not listed), and
  Nancy Bajaj's team (collections and sales). A sales lead is on a caller's list while it is being worked: given
  to the caller, dialled by the team or due a call-back in the last ``WORK_DAYS`` days, or with a real talk in the last
  ``TALK_DAYS`` days. Its calls count from ``TALK_DAYS`` days back.

The collection reports' figures and checks stay on collection leads only; these leads get their own sections, and the
calling team its own report (side ``CALLING``).
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta

from analytics.bootcamp_collections import BOT, DEFERRED, LOST, _call, _data, _fields, _note_text
from analytics.collection_cycle import is_enrolment
from analytics.collection_scorecard import PUJA_TLS, hierarchy
from integrations.timeutil import IST, utc

KIND_COLLECTION, KIND_CHATFAIL, KIND_SALES = "collection", "chatfail", "sales"
KIND_NAMES = {KIND_CHATFAIL: "Chat and failed-payment leads", KIND_SALES: "Sales leads"}
CALLING = "Calling team"
CALLING_LEAD = "Anmol Gakhar"  # the group "ID ANMOL" is Anmol's; the user named no other team leader
CALLING_TEAM = ("Dibya Shankar Jha", "Deepak Kumar Singh", "Ritik Pathak", "Nirbhay", "Vijay Verma")
NANCY_SALES = PUJA_TLS["Nancy Bajaj"]
WORK_DAYS = 7
TALK_DAYS = 30
REAL_SECS = 120
EXTRA = "extra"
CALLING_COURSE = re.compile(r"independent director", re.I)


def kind_of(l: dict) -> str:
    return l.get("kind") or KIND_COLLECTION


def read_chatfail_sheet(path: str) -> list[dict]:
    """The chat/failed-payment sheet's rows of Anmol's team: phone (10 digits), type, bootcamp, date, assigned owner,
    the sheet's team and status (Pending, Recovered, Drop) and amount paid."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(wb.worksheets[0].iter_rows(values_only=True))
    finally:
        wb.close()
    head = [str(h or "").strip() for h in rows[0]]
    out = []
    for r in rows[1:]:
        d = dict(zip(head, r))
        phone = re.sub(r"\D", "", str(d.get("Phone Number") or "").split(".")[0])[-10:]
        if not phone or str(d.get("Verticals") or "").strip() not in ("Team Anmol", ""):
            continue
        day = d.get("Date")
        out.append({"phone": phone, "type": str(d.get("Type") or "").strip(), "bootcamp": str(d.get("Bootcamp Name") or "").strip(),
                    "date": day.date().isoformat() if isinstance(day, datetime) else str(day or "")[:10],
                    "owner": str(d.get("Assigned Owner") or "").strip(), "team": str(d.get("Team") or "").strip(),
                    "status": str(d.get("Status") or "").strip(), "amount": float(d.get("Amount Paid") or 0)})
    return out


def short_camp(name: str) -> str:
    """"Bootcamp | US Accounting & Bookkeeping - Nov 14, Nov 15, ..." -> "US Accounting & Bookkeeping"."""
    return re.sub(r"\s+-\s+.*$", "", re.sub(r"^\s*Bootcamp\s*\|\s*", "", name or "")).strip() or "—"


def other_course(raw: dict) -> bool:
    """A calling-team sales lead of a course the team does not sell."""
    return raw.get("kind") == KIND_SALES and raw.get("team") == "calling" and not CALLING_COURSE.search(raw.get("mx_Enquired_Course") or "")


def sheet_owner(name: str, team: dict) -> str:
    """The sheet's owner spelled as in LeadSquared ("NIkita Agarwal", "Shwetha Pal")."""
    key = lambda n: re.sub(r"(?<=[st])h", "", n.lower().strip())
    return next((n for n in [*team, *CALLING_TEAM] if key(n) == key(name)), name.strip())


def placement(caller: str, team: dict) -> tuple[str, str, str] | None:
    """(side, AD, TL) for a caller of the calling team or Anmol's team; None for anyone else."""
    if caller in CALLING_TEAM:
        return CALLING, CALLING_LEAD, CALLING_LEAD
    t = team.get(caller)
    return (t[0], t[1], t[2]) if t and t[0] == "Puja / Anmol" and t[2] != "(AD)" else None


def build(lead: dict, acts: list[dict], cut: datetime, team: dict) -> dict | None:
    """One extra lead in the collection lead's shape (before ``facts.lead_facts``), or None when it is not on a list."""
    kind, sheet = lead["kind"], lead.get("sheet") or {}
    if other_course(lead):
        return None
    caller = (lead.get("OwnerIdName") or "").strip()
    where = placement(caller, team)
    if not where and kind == KIND_CHATFAIL:
        caller = sheet_owner(sheet.get("owner") or "", team)
        where = placement(caller, team)
    if not where:
        return None
    side, ad, tl = where
    if kind == KIND_CHATFAIL and sheet.get("date"):
        start = datetime.strptime(sheet["date"], "%Y-%m-%d").replace(tzinfo=IST)
    else:
        start = (cut - timedelta(days=TALK_DAYS)).astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    acts = sorted((a for a in acts if utc(a.get("CreatedOn"))), key=lambda a: a["CreatedOn"])
    owners = [(utc(a["CreatedOn"]), (_data(a).get("CurrentOwner") or "").strip()) for a in acts if a.get("EventCode") == 3001]
    to_caller = [t for t, o in owners if o == caller and t <= cut]
    assigned = to_caller[-1] if to_caller else (utc(lead.get("mx_Assigned_On")) or utc(lead.get("CreatedOn")) or start)
    if kind == KIND_CHATFAIL:
        assigned = max(assigned, start)
    same = lambda who: who == caller or (placement(who, team) or ("",))[0] == side
    calls = [c | {"team": same(c["by"])} for c in (_call(a) | {"id": a.get("Id")} for a in acts if a.get("EventCode") in (21, 22))
             if c["t"] and c["t"] >= start and c["t"] <= cut and not BOT.search(c["by"])]
    stages = [(utc(a["CreatedOn"]), (_data(a).get("CurrentStage") or "").strip(), _data(a).get("Comment") or "") for a in acts
              if a.get("EventCode") == 3002 and start <= utc(a["CreatedOn"]) <= cut]
    forms = [{"t": utc(a["CreatedOn"]), "status": (_fields(a).get("Status") or "").replace("\xa0", " "),
              "due": utc(_fields(a).get("mx_Custom_1")), "note": _note_text(a)} for a in acts
             if a.get("EventCode") == 103 and start <= utc(a["CreatedOn"]) <= cut]
    enrolled_at = next((t for t, s, c in stages if is_enrolment(s, c)), None)
    lost_at = next((t for t, s, _ in stages if s in LOST | DEFERRED), None)
    if kind == KIND_CHATFAIL:  # the sheet's own outcome counts as well
        if sheet.get("status", "").lower() == "recovered" and not enrolled_at:
            enrolled_at = start
        if sheet.get("status", "").lower() == "drop" and not lost_at:
            lost_at = start
    if kind == KIND_SALES:
        recent = cut - timedelta(days=WORK_DAYS)
        worked = (assigned >= recent or any(c["out"] and c["team"] and c["t"] >= recent for c in calls)
                  or any(c["answered"] and c["dur"] >= REAL_SECS for c in calls)
                  or any(f["due"] and f["due"] >= recent for f in forms))
        if not worked:
            return None
    first, last = lead.get("FirstName") or "", lead.get("LastName") or ""
    phone = re.sub(r"\D", "", str(lead.get("Phone") or lead.get("Mobile") or ""))[-10:]
    if kind == KIND_CHATFAIL:
        what = f'{sheet.get("type") or "Chat/failed payment"} · {short_camp(sheet.get("bootcamp", ""))}'
    else:
        what = f'Sales · {lead.get("mx_Enquired_Course") or "course not recorded"}'
    return {"lead_id": lead["ProspectID"], "name": f"{first} {last}".strip() or "—", "phone": f"+91-{phone}" if phone else "",
            "kind": kind, "bootcamp": what, "label": what, "day": 1, "bootcamp_day": start.date().isoformat(),
            "caller": caller, "credited_by": "lsq", "current_owner": (lead.get("OwnerIdName") or "").strip(), "tl": tl, "ad": ad,
            "side": side, "assigned": assigned, "due": assigned, "calls": calls, "stages": stages, "forms": forms,
            "enrolled_at": enrolled_at if enrolled_at and enrolled_at <= cut else None, "lost_at": lost_at,
            "stage_now": lead.get("ProspectStage") or "", "sheet_status": sheet.get("status"), "sheet_amount": sheet.get("amount")}


def collect(run_dir: str, cut: datetime) -> list[tuple[dict, list[dict], datetime]]:
    """(lead, its activities, the day its calls count from) for every extra lead on a list; empty without ``extra/``."""
    d = os.path.join(run_dir, EXTRA)
    if not os.path.exists(os.path.join(d, "hist.jsonl")):
        return []
    from analytics.community_cycle import load_hist
    hist = load_hist(os.path.join(d, "hist.jsonl"))
    meta = json.load(open(os.path.join(d, "meta.json")))
    team = hierarchy(meta.get("member_groups") or {})
    out = []
    for raw in json.load(open(os.path.join(d, "leads.json"))):
        if raw["ProspectID"] not in hist:
            continue
        l = build(raw, hist[raw["ProspectID"]], cut, team)
        if l:
            out.append((l | {"data_dir": d}, hist[raw["ProspectID"]], datetime.strptime(l["bootcamp_day"], "%Y-%m-%d").replace(tzinfo=IST)))
    return out


def lead_fields(run_dir: str) -> dict:
    """Last Remark and Follow-up comments of the extra leads, read with them."""
    p = os.path.join(run_dir, EXTRA, "leads.json")
    if not os.path.exists(p):
        return {}
    keys = ("mx_Last_Remark", "mx_Followup_comments")
    return {r["ProspectID"]: v for r in json.load(open(p)) if (v := {k: r.get(k) for k in keys if r.get(k)})}


def other_course_count(run_dir: str) -> Counter:
    """Calling-team leads of other courses, per caller (for the report's data note)."""
    p = os.path.join(run_dir, EXTRA, "leads.json")
    return Counter((r.get("OwnerIdName") or "").strip() for r in json.load(open(p)) if other_course(r)) if os.path.exists(p) else Counter()


def auto_grade(l: dict, has_notes: bool) -> dict | None:
    """A grade without a reader for a sales or chat/failed-payment lead nobody has talked to yet and with no Notes: not
    connected, or call-back requested when a call-back was saved. Everything else is read."""
    if kind_of(l) == KIND_COLLECTION or l["real_talks"] or has_notes or l["enrolled"] or l["dropped"]:
        return None
    return {"status": "callback" if l["follow_ups"] else "notconnected", "last_talk": "—", "payment": "—", "iit_pitch": "Not discussed",
            "next": "First real talk", "auto": True}
