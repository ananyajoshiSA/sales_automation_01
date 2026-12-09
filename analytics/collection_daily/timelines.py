"""One reading file per open lead for the graders: every call (with its Salesa transcript where one matched), every
LeadSquared comment (stage changes, disposition notes and call-back times, other activity notes), every Note from the
Notes tab and the lead's comment fields — never the pool sheet's comments (the user's rule, 12 Nov 2026). Also fetches
what those files need: the lead comment fields and the transcripts (within TranscriptClient's limits, saving after
every batch so a refusal loses nothing).
"""

from __future__ import annotations

import html
import json
import os
import re
from datetime import datetime, timedelta

from analytics.bootcamp_collections import _call, _data, _fields, _note_text
from analytics.collection_daily.facts import hist_of
from integrations.leadsquared import LeadSquaredClient
from integrations.timeutil import IST, utc
from integrations.transcripts import TranscriptClient
from integrations.transcripts.client import Call, match_to_calls, normalize_phone

LEAD_FIELDS = ("mx_Last_Remark", "mx_Followup_comments")


def text(raw: str | None) -> str:
    """Note HTML (Zipteams writes styled divs) as plain text."""
    t = re.sub(r"<br\s*/?>|</(?:p|div|li|h\d)>", " / ", raw or "", flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"(?:\s*/\s*)+", " / ", re.sub(r"[ \t\r\n]+", " ", t)).strip(" /")


def ist(t: datetime | None) -> str:
    return t.astimezone(IST).strftime("%a %d %b %H:%M") if t else "—"


def load_notes(run_dir: str) -> dict[str, list[dict]]:
    out = {}
    path = os.path.join(run_dir, "notes.jsonl")
    if os.path.exists(path):
        for line in open(path):
            d = json.loads(line)
            out[d["lead_id"]] = d["notes"]
    return out


def fetch_lead_fields(run_dir: str, tags: list[str]) -> dict:
    """Last Remark and Follow-up comments for every lead of the given collection tags (a few requests per tag). Read-only."""
    tags = sorted({t for t in tags if t})
    got, c = {}, LeadSquaredClient()
    for t in tags:
        for l in c.iter_leads("mx_Bootcamp_collections", t, page_size=1000, columns=["ProspectID", *LEAD_FIELDS]):
            v = {k: l.get(k) for k in LEAD_FIELDS if l.get(k)}
            if v:
                got[l["ProspectID"]] = v
    json.dump(got, open(os.path.join(run_dir, "lead_fields.json"), "w"), indent=1, ensure_ascii=False)
    return got


def fetch_transcripts(tx_dir: str, phones: list[str], fresh_after: datetime | None = None) -> tuple[int, int]:
    """One run (at most 9 requests of 10 numbers) for numbers not fetched yet, or (with ``fresh_after``) last fetched before
    that time; returns (fetched, still to fetch)."""
    os.makedirs(tx_dir, exist_ok=True)
    need = sorted({n for n in (normalize_phone(p) for p in phones) if n})

    def fresh(n: str) -> bool:
        f = os.path.join(tx_dir, n.lstrip("+") + ".json")
        return os.path.exists(f) and (fresh_after is None or os.path.getmtime(f) >= fresh_after.timestamp())
    todo = [n for n in need if not fresh(n)]
    client, got = TranscriptClient(max_retries=0), 0
    for i in range(0, min(len(todo), 90), 10):
        chunk = todo[i:i + 10]
        try:
            raw = client.search_raw(chunk)
        except Exception:  # the service limits requests a minute account-wide; what is saved stays saved
            break
        for n in chunk:
            key = next((k for k in raw if normalize_phone(k) == n), n)
            json.dump(raw.get(key) or {}, open(os.path.join(tx_dir, n.lstrip("+") + ".json"), "w"))
        got += len(chunk)
    return got, len(todo) - got


def without_transcript(leads: list[dict], tx_dirs: list[str], cut: datetime) -> list[str]:
    """Numbers of open leads with a real talk (answered, 2 min+) that no saved transcript matches. Salesa writes a
    transcript some hours after the call, so a number read the same day can lack one; these are read again."""
    out = []
    for l in leads:
        if l["enrolled"] or l["dropped"]:
            continue
        real = [c for c in l["calls"] if c["answered"] and c["dur"] >= 120 and c["t"] <= cut]
        if not real:
            continue
        api = [x for x in transcripts_for(l["phone"], tx_dirs) if x.has_transcript]
        got = match_to_calls(api, [{"activity_id": c["id"], "lead_number": l["phone"], "t": c["t"], "duration": c["dur"]} for c in real])
        if any(c["id"] not in got for c in real):
            out.append(l["phone"])
    return out


def transcripts_for(phone: str, tx_dirs: list[str]) -> list[Call]:
    n = normalize_phone(phone)
    for d in tx_dirs:  # the first copy found: the run's own, then older runs' for earlier calls
        p = os.path.join(d, (n or "").lstrip("+") + ".json")
        if n and os.path.exists(p):
            g = json.load(open(p)) or {}
            return [Call.from_api(n, kind, r) for kind, key in (("sales", "sales_call"), ("support", "support_calls")) for r in g.get(key) or []]
    return []


def events(lead: dict, acts: list[dict], notes: list[dict], cut: datetime, tx_dirs: list[str]) -> list[tuple[datetime, str]]:
    api = [x for x in transcripts_for(lead["phone"], tx_dirs) if x.has_transcript]
    matched = match_to_calls(api, [{"activity_id": c["id"], "lead_number": lead["phone"], "t": c["t"], "duration": c["dur"]}
                                   for c in lead["calls"] if c["answered"]])
    ev = []
    for a in acts:
        t, code = utc(a.get("CreatedOn")), a.get("EventCode")
        if not t or t > cut:
            continue
        if code in (21, 22):
            c = _call(a)
            line = f"CALL {'OUT' if c['out'] else 'IN '} by {c['by'] or '?'} · {c['status']} · {c['dur']}s"
            if (m := matched.get(a.get("Id"))):
                line += f"\n    TRANSCRIPT (no speaker labels): {' '.join(m[0].transcript.split())[:6000]}"
            ev.append((t, line))
        elif code == 3002:
            d = _data(a)
            com = d.get("Comment") or ""
            ev.append((t, f"STAGE {d.get('PreviousStage')} -> {d.get('CurrentStage')} by {d.get('CreatedBy')}"
                       + (f" · comment: {text(com)}" if com and not com.startswith('{"ActionType"') else "")))
        elif code == 3001:
            d = _data(a)
            ev.append((t, f"OWNER {d.get('PreviousOwner')} -> {d.get('CurrentOwner')}"))
        elif code == 103:
            f = _fields(a)
            due = utc(f.get("mx_Custom_1"))
            ev.append((t, f"DISPOSITION by {_data(a).get('CreatedByName')} · {f.get('Status')}"
                       + (f" · call-back set for {ist(due)}" if due else "") + f" · note: {text(_note_text(a))}"))
        elif (txt := text(_note_text(a))) and code != 97:  # 97: the disposition form itself, already read above
            ev.append((t, f"NOTE ({a.get('EventName')}) by {_data(a).get('CreatedByName') or ''}: {txt}"))
    for n in notes:
        t = utc(n["t"])
        if t and t <= cut:
            ev.append((t, f"NOTE (Notes tab) by {n['by']}: {text(n['text'])}"))
    return sorted(ev, key=lambda e: e[0])


def fetch_tasks(run_dir: str, lead_ids: list[str]) -> int:
    """Each lead's LeadSquared tasks, open and done, into ``<run_dir>/tasks.json`` (resumable); returns how many leads
    were read now. Read-only. The user, 27 Nov 2026: read Notes, comments, tasks and transcripts before giving lead
    information."""
    path = os.path.join(run_dir, "tasks.json")
    have = json.load(open(path)) if os.path.exists(path) else {}
    client, n = LeadSquaredClient(), 0
    try:
        for i in lead_ids:
            if i in have:
                continue
            have[i] = [{"name": t.get("Name"), "due": t.get("DueDate"), "done": status == "1",
                        "note": text(t.get("Description") or "")[:200]}
                       for status in ("0", "1") for t in client.get_lead_tasks(i, status)]
            n += 1
            if n % 25 == 0:  # saved as it goes: a killed run (a time limit sends SIGTERM) keeps what it read
                json.dump(have, open(path, "w"))
    finally:  # what was read stays read, even when the admission gate defers the rest
        json.dump(have, open(path, "w"))
    return n


def tasks_line(tasks: list[dict], cut: datetime) -> str:
    """The tasks as one header line, due times in IST (LeadSquared gives them in UTC)."""
    if not tasks:
        return "none"
    out = []
    for t in sorted(tasks, key=lambda t: t["due"] or ""):
        due = utc(t["due"]) if t["due"] else None
        state = "done" if t["done"] else ("open, overdue" if due and due < cut else "open")
        out.append(f"{t['name']} · due {ist(due) if due else '—'} · {state}" + (f" · {t['note']}" if t["note"] else ""))
    return "; ".join(out)


KIND_LINE = {
    "sales": "TYPE: SALES lead (not a collection): the caller is selling the course. Hot = ready to buy (payment mode and date "
             "discussed); To be counselled = interested with an objection; Connected = talked, no buying talk yet. Calls counted "
             "from {since}.",
    "chatfail": "TYPE: CHAT / FAILED-PAYMENT lead of a bootcamp (not a collection): the lead chatted or a payment failed; the caller "
                "recovers the sale. Hot = payment mode and date agreed; counted from {since}.",
}


def header(l: dict, cut: datetime, fields: dict, tasks: list[dict] | None = None) -> str:
    fu = "; ".join(f"due {ist(f['due'])}{' (agreed on a call)' if f.get('source') == 'talk' else ''} "
                   f"({'kept' if f['kept'] else 'not kept' if f['kept'] is False else 'not due yet'})"
                   for f in l["follow_ups"]) or "none saved"
    kind = l.get("kind") or "collection"
    first = (f"LEAD {l['lead_id']} · number {l['phone']} · {l['bootcamp']} · D{l['day']}\n" if kind == "collection" else
             f"LEAD {l['lead_id']} · number {l['phone']} · {l['bootcamp']}\n" + KIND_LINE[kind].format(since=ist(l['assigned'])) + "\n")
    return (first +
            f"caller {l['caller']} (TL {l['tl']}, AD {l['ad']}) · allocated {ist(l['allocated'])} · 48-hour deadline {ist(l['deadline'])} · "
            f"LSQ stage at cut {l['stage'] or l['stage_now']}\n"
            f"facts at cut {cut.astimezone(IST):%Y-%m-%d %H:%M}: dials {l['dials']} on {l['dial_days']} days · real talks (answered 120s+) "
            f"{l['real_talks']} · first pick-up {ist(l['first_pickup'])} · first real talk {ist(l['first_real'])} · last real talk {ist(l['last_real'])}\n"
            f"follow-ups (call-backs saved in LSQ, or agreed on a call per an earlier grade): {fu} · missed calls from the lead, not called back: {len(l['unreturned_calls'])}\n"
            + (f"LEAD COMMENT FIELDS (LSQ): {fields}\n" if fields else "")
            + (f"LSQ TASKS (callers' own reminders; due times IST): {tasks_line(tasks, cut)}\n" if tasks is not None else ""))


def write(run_dir: str, leads: list[dict], cut: datetime, tx_dirs: list[str], since: datetime | None = None,
          always: set[str] | None = None) -> list[dict]:
    """Timelines for the open leads (only those with new activity since ``since``, if given, plus the ``always`` ones,
    such as leads never graded); returns the index."""
    out_dir = os.path.join(run_dir, "tl")
    os.makedirs(out_dir, exist_ok=True)
    notes = load_notes(run_dir)
    fields = json.load(open(os.path.join(run_dir, "lead_fields.json"))) if os.path.exists(os.path.join(run_dir, "lead_fields.json")) else {}
    from analytics.collection_daily.extra import lead_fields
    fields = {**lead_fields(run_dir), **fields}
    tpath = os.path.join(run_dir, "tasks.json")
    tasks = json.load(open(tpath)) if os.path.exists(tpath) else None
    hists = {}
    index = []
    for l in leads:
        if l["enrolled"] or l["dropped"]:
            continue
        if l["data_dir"] not in hists:
            hists[l["data_dir"]] = hist_of(l["data_dir"])
        start = datetime.strptime(l["bootcamp_day"], "%Y-%m-%d").replace(tzinfo=IST) - timedelta(days=3)
        acts = [a for a in hists[l["data_dir"]].get(l["lead_id"]) or [] if utc(a.get("CreatedOn")) and utc(a["CreatedOn"]) >= start]
        ev = events(l, acts, notes.get(l["lead_id"], []), cut, tx_dirs)
        if since and l["lead_id"] not in (always or set()) and not any(t > since for t, _ in ev):
            continue
        path = os.path.join(out_dir, l["lead_id"] + ".txt")
        open(path, "w").write(header(l, cut, fields.get(l["lead_id"]), None if tasks is None else tasks.get(l["lead_id"], [])) + "\n" + "\n".join(f"{ist(t)} IST  {x}" for t, x in ev) + "\n")
        index.append({"lead_id": l["lead_id"], "side": l["side"], "real_talks": l["real_talks"], "file": path,
                      "transcripts": sum(1 for _, x in ev if "TRANSCRIPT" in x)})
    json.dump(index, open(os.path.join(out_dir, "index.json"), "w"), indent=1)
    return index
