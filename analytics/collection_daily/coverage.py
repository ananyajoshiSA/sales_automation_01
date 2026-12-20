"""Every bootcamp the pool sheet holds for a team must be in the run's lead data before anything is graded or listed
(the user, 18 Dec 2026, after the 5 Dec and 12 Dec bootcamps fell out of both teams' reports from 15 to 18 Dec:
"don't make this mistake again for any team").

For each team and bootcamp day of the collection month and the month before, the pool sheet's Mastersheet leads are
counted against the leads the reports read (``facts.collect``). The tagged leads in the run's folders are counted
separately, straight from the downloaded files, so a fault in reading the folders cannot hide itself. The run stops
when
- a bootcamp's downloaded leads with the teams' callers are mostly (half or more) missing from the reports: the
  reports dropped them (the 18 Dec fault);
- a bootcamp in the pool sheet has no tagged leads downloaded at all while LeadSquared has a tag for it: the download
  did not cover it. A bootcamp LeadSquared has no tag for yet (tags are made after a bootcamp ends: the 12 Dec one
  was tagged on 15 Dec) is listed, not stopped on.
A smaller gap (5+ leads and 5%+) between the sheet and the reports for a team and bootcamp is listed, to explain in
the report notes; a new bootcamp still with the AD, not yet given to callers, shows up here too.

    python -m analytics.collection_daily.coverage <run_dir>
"""

from __future__ import annotations

import glob
import json
import os
import sys
from collections import Counter
from datetime import timedelta

from analytics.bootcamp_collections import parse_tag

MISSING_SHARE = 0.5
GAP_LEADS, GAP_SHARE = 5, 0.05


class CoverageError(SystemExit):
    pass


def downloaded(run_dir: str) -> tuple[Counter, Counter, set[str] | None]:
    """(tagged leads per bootcamp day, of which owned by a collection team's caller, the bootcamp days LeadSquared has
    a tag for or None when a folder does not say) in every folder of the run, read from the files themselves."""
    tagged, with_callers = Counter(), Counter()
    tag_days: set[str] | None = set()
    for meta_path in sorted(glob.glob(os.path.join(run_dir, "w*", "meta.json"))):
        d = os.path.dirname(meta_path)
        meta = json.load(open(meta_path))
        callers = set(meta.get("team_callers") or [])
        if tag_days is not None and "tag_days" in meta:
            tag_days |= set(meta["tag_days"])
        else:
            tag_days = None
        path = os.path.join(d, "tagged_leads.json")
        if not os.path.exists(path):
            continue
        for l in json.load(open(path)):
            day = parse_tag(l.get("mx_Bootcamp_collections"))[1]
            if day:
                tagged[day] += 1
                with_callers[day] += (l.get("OwnerIdName") or "").strip() in callers
    return tagged, with_callers, (tag_days or None)


def assess(sheet: dict[tuple[str, str], int], read: dict[tuple[str, str], int], tagged: Counter, with_callers: Counter,
           tag_days: set[str] | None = None) -> tuple[list[str], list[str]]:
    """(problems that stop the run, gaps to list) from the sheet's and the reports' leads per (team, bootcamp day),
    the downloaded tagged leads per bootcamp day and the days LeadSquared has a tag for (None: not known)."""
    stops, gaps = [], []
    read_day = Counter()
    for (_, day), n in read.items():
        read_day[day] += n
    for day, n in sorted(with_callers.items()):
        if n >= GAP_LEADS and read_day[day] < MISSING_SHARE * n:
            stops.append(f"{day} bootcamp: {n} tagged leads with the teams' callers were downloaded but only {read_day[day]} "
                         "are in the reports. The reports dropped them.")
    for (side, day), n in sorted(sheet.items()):
        got = read.get((side, day), 0)
        if n < GAP_LEADS:
            continue
        if not tagged[day] and tag_days is not None and day not in tag_days:
            gaps.append(f"{side}, {day} bootcamp: {n} leads in the pool sheet, but LeadSquared has no Bootcamp collections "
                        "tag for this bootcamp yet, so it is not in the reports until it is tagged.")
        elif not tagged[day]:
            stops.append(f"{side}, {day} bootcamp: the pool sheet has {n} leads but none were downloaded from LeadSquared. "
                         "The download did not cover this bootcamp.")
        elif n - got >= GAP_LEADS and n - got >= GAP_SHARE * n:
            why = " (not given to the team's callers in LeadSquared yet?)" if got < MISSING_SHARE * n else ""
            gaps.append(f"{side}, {day} bootcamp: {got} of the pool sheet's {n} leads are in the reports{why}.")
    return stops, gaps


def check(run_dir: str, leads: list[dict]) -> list[str]:
    """Stop (``CoverageError``) when a bootcamp is missing from the reports; return the smaller gaps."""
    from analytics.collection_daily import facts
    from analytics.collection_daily.management import sheet_rows  # management builds on the reports; read late
    pool = os.path.join(run_dir, "bootcamp_pool.xlsx")
    month = facts.collection_month(run_dir)
    sheet, notes = Counter(), []
    if os.path.exists(pool) and month:
        before = (month - timedelta(days=1)).replace(day=1)
        for side in facts.SIDES:
            for r in sheet_rows(pool, f"{month:%B %Y}", side) + sheet_rows(pool, f"{before:%B %Y}", side):
                if r.get("start_date"):
                    sheet[(side, r["start_date"])] += 1
    else:
        notes.append("No pool sheet in the run yet: the reports were checked against the downloaded leads only.")
    seen = {(l["side"], l["lead_id"], l.get("bootcamp_day")) for l in leads if not l.get("community") and not l.get("kind")}
    read = Counter((side, day) for side, _, day in seen)
    stops, gaps = assess(sheet, read, *downloaded(run_dir))
    if stops:
        raise CoverageError("Bootcamp leads missing from the reports; nothing graded or listed:\n- " + "\n- ".join(stops)
                            + ("\nAlso:\n- " + "\n- ".join(gaps) if gaps else ""))
    return notes + gaps


def main() -> None:
    from analytics.collection_daily import facts
    run_dir = sys.argv[1]
    gaps = check(run_dir, facts.collect(run_dir, facts.read_at(run_dir)))
    print("No bootcamp is missing from the reports." + ("".join(f"\n- {g}" for g in gaps) if gaps else ""))


if __name__ == "__main__":
    main()
