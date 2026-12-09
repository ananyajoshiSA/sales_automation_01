"""Fetch the leads the daily collection reports carry besides bootcamp collections (the user, 9 Dec 2026). Read-only.

- **Chat and failed-payment leads** of Anmol's team: the rows of the chat/failed-payment sheet (``CHATFAIL_SHEET_ID``,
  downloaded as ``chatfail.xlsx``), each joined to its LeadSquared lead (marked ``chatfail`` in the Company field) by
  phone number.
- **Sales leads** of the calling team (LeadSquared group "ID ANMOL") and of Nancy Bajaj's team: open leads they own
  that are not collection or chat/failed-payment leads, given to the caller or touched in the last ``CANDIDATE_DAYS``
  days. ``analytics.collection_daily.extra`` keeps the ones being worked, from their call histories.

Writes ``<run_dir>/extra/``: ``leads.json`` (LeadSquared rows with ``kind``, ``team`` and, for sheet leads, ``sheet``),
``ids.json`` (for ``scripts/fetch_lead_histories.py``) and ``meta.json`` (read time, every user's groups).

    python scripts/fetch_extra_leads.py <run_dir>
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta

from analytics.collection_daily.extra import CALLING_TEAM, NANCY_SALES, read_chatfail_sheet
from analytics.collection_scorecard import AD_OF_TL
from integrations.leadsquared import LeadSquaredClient
from integrations.timeutil import IST, utc

CANDIDATE_DAYS = 14
CLOSED = {"course enrolled", "not interested", "invalid", "invalid lead", "irrelevant lead", "invalid number", "duplicate",
          "booking fees received", "may buy later"}
COLUMNS = ["ProspectID", "FirstName", "LastName", "Phone", "Mobile", "OwnerId", "OwnerIdName", "ProspectStage", "CreatedOn",
           "mx_Assigned_On", "ProspectActivityDate_Max", "mx_Enquired_Course", "Company", "mx_Bootcamp_collections", "Source",
           "mx_Last_Remark", "mx_Followup_comments"]


def digits(p) -> str:
    return re.sub(r"\D", "", str(p or "").split(".")[0])[-10:]


def main(run_dir: str) -> int:
    out_dir = os.path.join(run_dir, "extra")
    os.makedirs(out_dir, exist_ok=True)
    c = LeadSquaredClient()
    fetched = datetime.now(IST)
    users = [u for u in c.get_users() if str(u.get("StatusCode")) == "0"]
    name = lambda u: f'{u.get("FirstName") or ""} {u.get("LastName") or ""}'.strip()
    groups = {name(u): u.get("MemberOfGroups") or [] for u in users}
    ids_of = {name(u): u["ID"] for u in users}

    rows: dict[str, dict] = {}
    # chat and failed-payment leads: the sheet's rows, joined by phone to the leads LeadSquared marks chatfail
    from integrations.gsheets.client import download_xlsx, sheet_id
    path = os.path.join(out_dir, "chatfail.xlsx")
    download_xlsx(sheet_id("CHATFAIL_SHEET_ID"), path)
    by_phone = {}
    for l in c.iter_leads("Company", "chatfail", page_size=1000, columns=COLUMNS):
        for p in (l.get("Phone"), l.get("Mobile")):
            if digits(p):
                by_phone.setdefault(digits(p), l)
    unmatched = 0
    for r in read_chatfail_sheet(path):
        l = by_phone.get(r["phone"])
        if not l:
            unmatched += 1
            continue
        rows[l["ProspectID"]] = {**l, "kind": "chatfail", "sheet": r}
    # sales leads of the calling team and Nancy's team
    since = fetched - timedelta(days=CANDIDATE_DAYS)
    for team, callers in (("calling", CALLING_TEAM), ("nancy", NANCY_SALES)):
        for who in callers:
            if who not in ids_of:
                print(f"not an active LeadSquared user: {who}", file=sys.stderr)
                continue
            for l in c.iter_leads("OwnerId", ids_of[who], page_size=1000, columns=COLUMNS):
                if l["ProspectID"] in rows or (l.get("ProspectStage") or "").strip().lower() in CLOSED:
                    continue
                if (l.get("mx_Bootcamp_collections") or "").strip() or (l.get("Company") or "").strip().lower() == "chatfail":
                    continue  # collection and chat/failed-payment leads have their own sections
                if not any((t := utc(l.get(k))) and t >= since for k in ("mx_Assigned_On", "ProspectActivityDate_Max")):
                    continue
                rows[l["ProspectID"]] = {**l, "kind": "sales", "team": team}
    json.dump(list(rows.values()), open(os.path.join(out_dir, "leads.json"), "w"))
    json.dump(sorted(rows), open(os.path.join(out_dir, "ids.json"), "w"))
    json.dump({"fetched_at_utc": fetched.astimezone().isoformat(), "member_groups": groups, "ad_of_tl": AD_OF_TL},
              open(os.path.join(out_dir, "meta.json"), "w"))
    kinds = {}
    for r in rows.values():
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    print(f"extra leads: {kinds}; chat/failed-payment sheet rows not found in LeadSquared: {unmatched}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
