"""Counselling-order check: did the caller profile the lead, set goals and find the pain points before pitching course or price?

Every answered call of 60 seconds or more since the previous working day is listed per lead. Claude reads each call's
transcript (brief: docs/counselling_brief.md) and writes one verdict per call: followed, partial, skipped, no_pitch or
not_judged (no transcript text). The morning build turns the verdicts into a section of the PDF and sheets in the workbook;
calls that skipped counselling are listed on their own, with the lead's mobile number and the recording.

    python -m analytics.daily_plan counsel-prepare 2026-12-21 [--batches 12]
"""

from __future__ import annotations

import glob
import json
import os
from collections import Counter, defaultdict

from analytics.daily_plan.common import Snap
from analytics.daily_plan.pdf import cut, e
from analytics.daily_plan.workbook import hdr, put, title

MIN_SECS = 60
VERDICTS = ("followed", "partial", "skipped", "no_pitch", "not_judged")
DEFAULTS = {"caller": "", "lead_name": "", "phone": "", "owner": "", "call_time": "", "talk_s": 0, "transcript_found": False,
            "profiling": "none", "profiling_evidence": "", "goal": "none", "goal_evidence": "", "pain": "none", "pain_evidence": "",
            "course_or_price_pitched": False, "first_pitch_at": "", "lead_asked_price_first": False, "prior_counselling": False,
            "verdict": "not_judged", "pitch_quote": "", "coaching_note": "", "rec": ""}
STEPS = (("profiling", "Profiling"), ("goal", "Goal setting"), ("pain", "Pain points"))


def call_time(c: dict) -> str:
    return c["t"].strftime("%a %d %b %H:%M")


def target_calls(snap: Snap, since: str) -> dict[str, list[dict]]:
    """Answered team calls of MIN_SECS or more from ``since`` (a date) on, by lead. A call that LeadSquared logged twice counts once."""
    seen, out = set(), defaultdict(list)
    for c in snap.calls:
        if c["status"] != "Answered" or (c.get("duration") or 0) < MIN_SECS or c.get("user_id") not in snap.users:
            continue
        if c["t"].strftime("%Y-%m-%d") < since:
            continue
        key = (c["lead_id"], c["user_id"], c["start_utc"], c["duration"])
        if key not in seen:
            seen.add(key)
            out[c["lead_id"]].append(c)
    for v in out.values():
        v.sort(key=lambda c: c["t"])
    return out


def _line(snap: Snap, c: dict) -> str:
    return f"{call_time(c)} {c['direction'][:3]} {c['duration']}s by {c.get('caller') or snap.users.get(c.get('user_id'), '?')}"


def prepare(snap: Snap, since: str, dossier_dir: str, out_dir: str, batches: int = 12) -> dict:
    """Write ``batch_NN.txt`` (dossier path, a tab, the lead's target calls) for the readers. Leads without a dossier are not read."""
    os.makedirs(out_dir, exist_ok=True)
    calls = target_calls(snap, since)
    have, missing = [], {}
    for lid, cs in calls.items():
        path = os.path.join(dossier_dir, f"{lid}.txt")
        if os.path.exists(path):
            have.append((os.path.getsize(path), path, [_line(snap, c) for c in cs]))
        else:
            missing[lid] = [_line(snap, c) for c in cs]
    have.sort()
    n = max(1, min(batches, len(have)))
    files = []
    for k in range(n):
        f = os.path.join(out_dir, f"batch_{k:02d}.txt")
        open(f, "w").write("".join(f"{p}\t{' | '.join(ls)}\n" for _, p, ls in have[k::n]))
        files.append(f)
    json.dump(missing, open(os.path.join(out_dir, "no_dossier.json"), "w"))
    info = {"since": since, "calls": sum(len(v) for v in calls.values()), "leads": len(calls),
            "read_calls": sum(len(ls) for _, _, ls in have), "not_read_calls": sum(len(v) for v in missing.values()),
            "not_read_leads": len(missing), "batches": files}
    json.dump(info, open(os.path.join(out_dir, "info.json"), "w"), indent=1)
    return info


def load(out_dir: str) -> list[dict]:
    """The readers' verdicts, one row per call; a repeated call and lines that don't parse are dropped."""
    rows, seen = [], set()
    for f in sorted(glob.glob(os.path.join(out_dir, "out_*.jsonl"))):
        for ln in open(f):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(r, dict) or not r.get("lead_id") or not r.get("call_time"):
                continue
            key = (r["lead_id"], r["call_time"], r.get("caller"))
            if key in seen:
                continue
            seen.add(key)
            r = {**DEFAULTS, **r}
            if r["verdict"] not in VERDICTS:
                r["verdict"] = "not_judged"
            rows.append(r)
    return rows


def attach_recordings(rows: list[dict], snap: Snap) -> None:
    rec = {}
    for c in snap.calls:
        rec.setdefault((c["lead_id"], call_time(c)), c.get("recording_url") or "")
    for r in rows:
        r["rec"] = rec.get((r["lead_id"], r["call_time"]), "")


def missed(r: dict) -> str:
    parts = [f"{label} {'missed' if r[k] == 'none' else 'weak'}" for k, label in STEPS if r[k] != "done"]
    return "; ".join(parts) or "Pitch came before the steps"


def mmss(s) -> str:
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


def summary(rows: list[dict]) -> dict:
    by = defaultdict(Counter)
    for r in rows:
        by[r["caller"]][r["verdict"]] += 1
    team = sum(by.values(), Counter())
    judged = lambda c: c["followed"] + c["partial"] + c["skipped"]
    pct = lambda c: round(100 * (c["partial"] + c["skipped"]) / judged(c)) if judged(c) else None
    order = sorted(by, key=lambda k: (-(by[k]["skipped"] + by[k]["partial"]), k))
    full = lambda c: {v: c[v] for v in VERDICTS} | {"judged": judged(c), "pct": pct(c)}
    return {"callers": {k: full(by[k]) for k in order}, "team": full(team) | {"total": len(rows)}}


def _by_caller(rows: list[dict]) -> list[list]:
    S = summary(rows)
    out = [[k, v["judged"], v["followed"], v["partial"], v["skipped"], "-" if v["pct"] is None else f"{v['pct']}%", v["no_pitch"], v["not_judged"]]
           for k, v in S["callers"].items()]
    t = S["team"]
    out.append(["Team", t["judged"], t["followed"], t["partial"], t["skipped"], "-" if t["pct"] is None else f"{t['pct']}%", t["no_pitch"], t["not_judged"]])
    return out


def _key(r: dict):
    return (r["caller"], r["call_time"])


def section(rows: list[dict], info: dict, since_label: str) -> dict:
    """PDF section: headline, by caller, the calls that skipped counselling, the partial ones, the longest calls nobody could read."""
    S = summary(rows)["team"]
    skipped = sorted((r for r in rows if r["verdict"] == "skipped"), key=_key)
    partial = sorted((r for r in rows if r["verdict"] == "partial"), key=_key)
    nj = sorted((r for r in rows if r["verdict"] == "not_judged"), key=lambda r: -int(r["talk_s"] or 0))
    H = []
    if S["judged"]:
        H.append(f"<div class='box bad'><b>{S['skipped'] + S['partial']} of {S['judged']}</b> calls with a course or price pitch that could be read did not follow "
                 f"the order (profiling, goal setting, pain points, then course and price): <b>{S['skipped']}</b> skipped counselling, <b>{S['partial']}</b> pitched "
                 f"before the goal or pain points were explored. Only <b>{S['followed']}</b> followed it.</div>")
    else:
        H.append("<div class='box warn'>No call with a course or price pitch could be read, so the counselling order is not judged.</div>")
    note = (f"{S['not_judged']} of {S['total']} calls ({round(100 * S['not_judged'] / S['total']) if S['total'] else 0}%) had no transcript text "
            f"(or were not the lead) and could not be judged: a team leader listens to the longest (list below; all of them on the workbook sheet "
            f"'Counselling - listen'). Calls of {MIN_SECS} seconds or more from {since_label} on.")
    if info.get("not_read_calls"):
        nc, nl = info["not_read_calls"], info["not_read_leads"]
        note += f" {nc} call{'s' * (nc != 1)} on {nl} lead{'s' * (nl != 1)} outside the prepared lead list {'were' if nc != 1 else 'was'} not read."
    if info.get("calls") and info["read_calls"] > S["total"]:
        note += f" Only {S['total']} of {info['read_calls']} calls were read by the readers: the rest are missing."
    H.append(f"<div class='box warn'>{e(note)}</div>")
    H.append("<h3>By caller</h3><table><tr><th style='width:24%'>Caller</th><th>Calls with a pitch</th><th>Followed the order</th><th>Partial</th><th>Skipped</th>"
             "<th>Not followed</th><th>No pitch</th><th>Not judged</th></tr>" +
             "".join("<tr>" + "".join(f"<td>{'<b>' if x[0] == 'Team' else ''}{e(c)}{'</b>' if x[0] == 'Team' else ''}</td>" for c in x) + "</tr>"
                     for x in _by_caller(rows)) + "</table>")
    H.append(f"<h3>Calls that skipped counselling ({len(skipped)}): action for the team leader</h3>")
    if skipped:
        H.append("<table><tr><th style='width:11%'>Caller</th><th style='width:17%'>Lead · mobile</th><th style='width:10%'>Call (IST)</th><th style='width:14%'>What was skipped</th>"
                 "<th style='width:24%'>Caller's words</th><th>What to ask before pitching</th></tr>" +
                 "".join(f"<tr><td><b>{e(r['caller'])}</b></td><td><b>{e(r['lead_name'])}</b><br><span class='ph'>☎ {e(r['phone'])}</span><div class='sub'>Owner: {e(r['owner'])}</div></td>"
                         f"<td>{e(r['call_time'])}<div class='sub'>{mmss(r['talk_s'])} min · pitch at {e(r['first_pitch_at'] or '?')}</div></td><td>{e(missed(r))}</td>"
                         f"<td>{e(cut(r['pitch_quote'], 170))}</td><td>{e(cut(r['coaching_note'], 260))}</td></tr>" for r in skipped) + "</table>")
    else:
        H.append("<p class='small'>None.</p>")
    H.append(f"<h3>Pitched before goal or pain points were explored ({len(partial)})</h3>")
    if partial:
        H.append("<table><tr><th style='width:11%'>Caller</th><th style='width:20%'>Lead · mobile</th><th style='width:11%'>Call (IST)</th><th style='width:17%'>What was weak</th><th>What to ask before pitching</th></tr>" +
                 "".join(f"<tr><td>{e(r['caller'])}</td><td><b>{e(r['lead_name'])}</b><br><span class='ph'>☎ {e(r['phone'])}</span></td><td>{e(r['call_time'])}<div class='sub'>{mmss(r['talk_s'])} min</div></td>"
                         f"<td>{e(missed(r))}</td><td>{e(cut(r['coaching_note'], 240))}</td></tr>" for r in partial) + "</table>")
    else:
        H.append("<p class='small'>None.</p>")
    top = nj[:15]
    H.append(f"<h3>Longest calls with no transcript text: listen to these first ({len(top)} of {len(nj)})</h3>")
    if top:
        H.append("<table><tr><th style='width:12%'>Caller</th><th style='width:20%'>Lead · mobile</th><th style='width:12%'>Call (IST)</th><th>What Zipteams noted (not checked)</th></tr>" +
                 "".join(f"<tr><td>{e(r['caller'])}</td><td><b>{e(r['lead_name'])}</b><br><span class='ph'>☎ {e(r['phone'])}</span></td><td>{e(r['call_time'])}<div class='sub'>{mmss(r['talk_s'])} min</div></td>"
                         f"<td>{e(cut(r['coaching_note'], 300))}</td></tr>" for r in top) + "</table>")
    return {"title": "Counselling check: did callers counsel before they pitched?", "contents": "Counselling check: profiling, goals and pain points before the pitch",
            "body": "".join(H)}


def _text(v):
    v = "" if v is None else v
    return "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) and not v.startswith("+91-") else v


def add_sheets(wb, rows: list[dict]) -> None:
    """Workbook sheets: the action list (skipped first, then partial), by caller, and the calls to listen to."""
    skipped = sorted((r for r in rows if r["verdict"] == "skipped"), key=_key)
    partial = sorted((r for r in rows if r["verdict"] == "partial"), key=_key)
    ws = wb.create_sheet("Counselling - action")
    title(ws, 1, f"Calls that skipped counselling ({len(skipped)}) and calls that pitched before goal or pain points ({len(partial)}): profiling, goal setting, pain points, then course and price")
    head = ["Verdict", "Caller", "Lead", "Mobile", "Lead owner", "Call (IST)", "Talk (m:ss)", "What was skipped", "Pitch at", "Lead asked price first?",
            "Caller's words", "What to ask before pitching", "Profiling heard", "Goal heard", "Pain heard", "Recording"]
    hdr(ws, 2, head, [10, 20, 22, 16, 20, 17, 9, 30, 9, 10, 50, 50, 34, 30, 30, 40])
    for k, r in enumerate(skipped + partial, 3):
        vals = [r["verdict"], r["caller"], r["lead_name"], r["phone"], r["owner"], r["call_time"], mmss(r["talk_s"]), missed(r), r["first_pitch_at"],
                "yes" if r["lead_asked_price_first"] else "no", r["pitch_quote"], r["coaching_note"], r["profiling_evidence"], r["goal_evidence"],
                r["pain_evidence"], r["rec"]]
        for j, v in enumerate(vals, 1):
            put(ws, k, j, _text(v), bold=j in (3, 4), fill="FBE0DE" if r["verdict"] == "skipped" else None)
    ws.freeze_panes = "D3"
    ws.auto_filter.ref = f"A2:{chr(64 + len(head))}{max(2 + len(skipped) + len(partial), 3)}"
    ws = wb.create_sheet("Counselling - by caller")
    title(ws, 1, "Counselling order by caller: calls of 60 seconds or more with a readable transcript")
    hdr(ws, 2, ["Caller", "Calls with a pitch", "Followed the order", "Partial", "Skipped", "Not followed", "No pitch on call", "Not judged"], [24, 12, 12, 10, 10, 12, 12, 10])
    for k, x in enumerate(_by_caller(rows), 3):
        for j, v in enumerate(x, 1):
            put(ws, k, j, v, bold=x[0] == "Team")
    ws = wb.create_sheet("Counselling - listen")
    nj = sorted((r for r in rows if r["verdict"] == "not_judged"), key=lambda r: -int(r["talk_s"] or 0))
    title(ws, 1, f"No transcript text for these {len(nj)} calls: a team leader listens, longest first")
    hdr(ws, 2, ["Caller", "Lead", "Mobile", "Lead owner", "Call (IST)", "Talk (m:ss)", "What Zipteams noted (not checked)", "Recording"], [20, 22, 16, 20, 17, 9, 70, 50])
    for k, r in enumerate(nj, 3):
        for j, v in enumerate([r["caller"], r["lead_name"], r["phone"], r["owner"], r["call_time"], mmss(r["talk_s"]), r["coaching_note"], r["rec"]], 1):
            put(ws, k, j, _text(v), bold=j in (2, 3))
