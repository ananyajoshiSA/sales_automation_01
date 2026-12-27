"""Daily bootcamp collection reports. A run folder holds one weekend folder per November bootcamp (w1, w2, ...), each
fetched by scripts/fetch_bootcamp_collections.py and scripts/fetch_lead_histories.py, plus notes.jsonl from
scripts/fetch_lead_notes.py. Steps:

  prepare  — fetch the lead comment fields and one run of transcripts (read-only), then write a timeline per open lead
             to <run_dir>/tl/ for the graders (only leads with activity after --since, if given)
  merge    — fold the readers' files (<run_dir>/grade/out*.json) into <run_dir>/judgements.json under <date>, checking
             each grade against the lead's calls
  morning  — build the call list for <day> from the facts and <run_dir>/judgements.json (lead_id → {date: grade})

    python -m analytics.collection_daily prepare <run_dir> [--since YYYY-MM-DDTHH:MM] [--no-fetch] [--prev <previous run_dir>]
    python -m analytics.collection_daily merge <run_dir> <date YYYY-MM-DD>
    python -m analytics.collection_daily morning <run_dir> <day YYYY-MM-DD> <out_dir> [--caller "Name"] [--no-xlsx]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
from datetime import date, datetime

from analytics.collection_daily import coverage, extra, facts, morning, timelines
from integrations.timeutil import IST


def judged_on(path: str, upto: date) -> dict:
    """Each lead's latest grade made on or before ``upto`` (the day the data was read)."""
    out = {}
    for lead_id, by_date in json.load(open(path)).items():
        dates = sorted(d for d in by_date if d <= upto.isoformat())
        if dates:
            out[lead_id] = by_date[dates[-1]]
    return out


def most_talks(leads: list[dict]) -> dict[str, int]:
    """A lead on two bootcamp lists has one grade; it is checked against the most real talks of its entries."""
    out: dict[str, int] = {}
    for l in leads:
        out[l["lead_id"]] = max(out.get(l["lead_id"], 0), l["real_talks"])
    return out


def merge(run_dir: str, day: str, leads: list[dict]) -> tuple[int, list[str]]:
    """Add the readers' grades under ``day``; returns (grades added, open leads still without a grade)."""
    path = os.path.join(run_dir, "judgements.json")
    store = json.load(open(path)) if os.path.exists(path) else {}
    by_id = {l["lead_id"]: l for l in leads}
    talks = most_talks(leads)
    added = 0
    for f in sorted(glob.glob(os.path.join(run_dir, "grade", "out*.json"))):
        for lead_id, g in json.load(open(f)).items():
            if lead_id in by_id:
                morning.check(by_id[lead_id], g, talks[lead_id])
                store.setdefault(lead_id, {})[day] = g
                added += 1
    json.dump(store, open(path, "w"), indent=1, ensure_ascii=False)
    missing = [l["lead_id"] for l in leads if not l["enrolled"] and not l["dropped"] and l["lead_id"] not in store]
    return added, missing


def regrade(leads: list[dict], jpath: str, cut: datetime, prev: str | None) -> set[str]:
    """Leads to grade again whatever ``--since`` says: those with a call the previous run did not have (the dialer can
    sync a call to LeadSquared hours after it was made, dated before the previous read; 8 Dec 2026: 17 leads), and
    those whose latest grade no longer fits their calls (``morning.check``)."""
    out = set()
    if prev:
        seen = {c["id"] for l in facts.collect(prev, facts.read_at(prev), extras=True) for c in l["calls"]}
        out |= {l["lead_id"] for l in leads if any(c["id"] not in seen and c["t"] <= cut for c in l["calls"])}
    if os.path.exists(jpath):
        judged = judged_on(jpath, cut.astimezone(IST).date())
        talks = most_talks(leads)
        for l in leads:
            if l["lead_id"] in judged and not (l["enrolled"] or l["dropped"]):
                try:
                    morning.check(l, judged[l["lead_id"]], talks[l["lead_id"]])
                except ValueError:
                    out.add(l["lead_id"])
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m analytics.collection_daily")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("run_dir")
    p.add_argument("--since")
    p.add_argument("--no-fetch", action="store_true")
    p.add_argument("--prev", help="the previous run folder: leads with calls it did not have are graded again")
    g = sub.add_parser("merge")
    g.add_argument("run_dir")
    g.add_argument("day")
    m = sub.add_parser("morning")
    m.add_argument("run_dir")
    m.add_argument("day")
    m.add_argument("out_dir")
    m.add_argument("--caller", help="one caller's sheet alone (a sample; the day's plan is not written)")
    m.add_argument("--no-xlsx", action="store_true", help="write the day's plan only, no call-list workbooks")
    m.add_argument("--side", help='"Mayur" or "Puja / Anmol": one team only (its plan is written for that team)')
    a = ap.parse_args(argv)
    cut = facts.read_at(a.run_dir)  # the data's own time, not the clock: a dial after the fetch is not "missed"
    leads = facts.collect(a.run_dir, cut, extras=True)
    if a.cmd in ("prepare", "morning"):  # stops when a bootcamp's leads are missing (the 15-18 Dec 2026 fault)
        for g in coverage.check(a.run_dir, leads):
            print("Bootcamp coverage:", g)
    if a.cmd == "prepare":
        # sales and chat/failed-payment leads nobody has talked to, with no Notes, are graded without a reader
        notes = timelines.load_notes(a.run_dir)
        auto = {l["lead_id"]: g for l in leads if (g := extra.auto_grade(l, bool(notes.get(l["lead_id"]))))}
        os.makedirs(os.path.join(a.run_dir, "grade"), exist_ok=True)
        json.dump(auto, open(os.path.join(a.run_dir, "grade", "out_auto.json"), "w"), indent=1)
        print(f"{len(auto)} sales and chat/failed-payment leads graded without a reader (no real talk, no Notes)")
        read = [l for l in leads if l["lead_id"] not in auto]
        tx = os.path.join(a.run_dir, "transcripts")
        older = sorted(glob.glob("data/**/transcripts", recursive=True), key=os.path.getmtime, reverse=True)
        tx_dirs = [tx] + [d for d in older if os.path.abspath(d) != os.path.abspath(tx)]
        if not a.no_fetch:
            timelines.fetch_lead_fields(a.run_dir, [l.get("tag") for l in leads])
            print("tasks read for %d leads" % timelines.fetch_tasks(a.run_dir, sorted({l["lead_id"] for l in read
                                                                                   if not l["enrolled"] and not l["dropped"]})))
            # every number with a real talk that no saved transcript covers, read again unless already read after the data
            todo = timelines.without_transcript(leads, tx_dirs, cut)
            print("transcripts fetched %d, still to fetch %d" % timelines.fetch_transcripts(tx, todo, fresh_after=cut))
        since = datetime.fromisoformat(a.since).replace(tzinfo=IST) if a.since else None
        jpath = os.path.join(a.run_dir, "judgements.json")
        graded = set(json.load(open(jpath))) if os.path.exists(jpath) else set()
        always = ({l["lead_id"] for l in read} - graded) | regrade(read, jpath, cut, a.prev)
        index = timelines.write(a.run_dir, read, cut, tx_dirs, since, always=always)
        print(f"{len(index)} timelines in {a.run_dir}/tl")
    elif a.cmd == "merge":
        added, missing = merge(a.run_dir, a.day, leads)
        print(f"{added} grades added; {len(missing)} open leads without a grade")
    else:
        day = date.fromisoformat(a.day)
        if a.side:
            leads = [l for l in leads if l["side"] == a.side]
        books, saved = morning.build(leads, judged_on(os.path.join(a.run_dir, "judgements.json"), cut.astimezone(IST).date()),
                                     day, cut, a.out_dir, a.caller, xlsx=not a.no_xlsx)
        print("\n".join(books + ([saved] if saved else [])))


if __name__ == "__main__":
    main()
