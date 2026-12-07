"""The IIT pitch check, shared by the discovery and follow-up audits: was the iHUB IIT Roorkee course pitched, and
every time the counsellor named IIT Roorkee without iHUB, what they said and what to say instead.

The reader writes ``iit_pitch`` in each result; the audit prompt's IIT Compliance cell must agree with it. Results
read before this check existed have no ``iit_pitch``: their status is taken from IIT Compliance, with no details.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from typing import Callable

STATUS = {"CORRECT": "Compliant", "MISTAKES": "Non-Compliant", "NOT_PITCHED": "Not Mentioned"}
MAX_MISTAKES = 5
e = lambda s: html.escape(str(s if s is not None else ""))

CSS = """.iit{padding:6px 8px;margin:8px 0;border-left:4px solid}.iit p{margin:2px 0}
.iit.bad{background:#fde8e7;border-color:#b3261e}.iit.ok{background:#e8f5ec;border-color:#1e7b3a}
.iit.no{background:#fde8e7;border-color:#b3261e}.iit table{margin-top:4px;background:#fff}.iit th{width:auto}
.iitno{color:#c00000;font-weight:bold;font-size:12px}.red{color:#c00000;font-weight:bold}"""


def of(result: dict) -> dict:
    """The lead's IIT pitch, always with status, summary and mistakes (an older result is derived from its sheet)."""
    p = result.get("iit_pitch")
    if isinstance(p, dict) and p.get("status") in STATUS:
        return {"status": p["status"], "summary": p.get("summary") or "", "mistakes": p.get("mistakes") or [],
                "count": p.get("count") or len(p.get("mistakes") or []), "recorded": True}
    status = {v: k for k, v in STATUS.items()}.get((result.get("sheet") or {}).get("IIT Compliance"), "NOT_PITCHED")
    return {"status": status, "summary": "", "mistakes": [], "count": 0, "recorded": False}


def problems(result: dict) -> list[str]:
    """What is wrong with a result's ``iit_pitch``. Quotes in it are checked with the rest of the result."""
    p = result.get("iit_pitch")
    if not isinstance(p, dict) or p.get("status") not in STATUS:
        return [f"iit_pitch.status must be one of {sorted(STATUS)}"]
    out = []
    want = STATUS[p["status"]]
    if (result.get("sheet") or {}).get("IIT Compliance") != want:
        out.append(f"IIT Compliance must be {want!r} when iit_pitch.status is {p['status']}")
    if not isinstance(p.get("summary"), str) or not p["summary"].strip():
        out.append("iit_pitch.summary missing or empty")
    ms = p.get("mistakes")
    if not isinstance(ms, list):
        return out + ["iit_pitch.mistakes must be a list"]
    if p["status"] == "MISTAKES":
        if not 1 <= len(ms) <= MAX_MISTAKES:
            out.append(f"iit_pitch.mistakes needs 1-{MAX_MISTAKES} items when status is MISTAKES")
        n = p.get("count")
        if not isinstance(n, int) or isinstance(n, bool) or n < len(ms):
            out.append("iit_pitch.count must be a whole number, at least the number of mistakes listed")
    elif ms:
        out.append("iit_pitch.mistakes must be empty unless status is MISTAKES")
    for i, m in enumerate(ms, 1):
        if not isinstance(m, dict) or not all(isinstance(m.get(k), str) and m[k].strip() for k in ("call", "said", "why", "say_instead")):
            out.append(f"iit_pitch.mistakes[{i}] needs call, said, why and say_instead")
            continue
        if '"' in m["said"] or len(m["said"]) < 6:
            out.append(f"iit_pitch.mistakes[{i}].said must be the counsellor's exact words (6+ characters, no quote marks)")
        if not re.search(r"\bihub\b", m["say_instead"], re.I):
            out.append(f"iit_pitch.mistakes[{i}].say_instead must say iHUB IIT Roorkee")
    return out


def quoted(result: dict) -> list[str]:
    """Every phrase the check must find word for word: each mistake's ``said`` and quotes in the summary."""
    p = result.get("iit_pitch")
    if not isinstance(p, dict):
        return []
    out = [m["said"] for m in p.get("mistakes") or [] if isinstance(m, dict) and isinstance(m.get("said"), str)]
    return out + re.findall(r'"([^"]{6,})"', p.get("summary") or "")


def html_block(result: dict, where: str = "these calls") -> str:
    """The lead PDF's IIT box, right under the compliance flag."""
    p = of(result)
    summary = f"<p>{e(p['summary'])}</p>" if p["summary"] else ""
    if p["status"] == "NOT_PITCHED":
        return (f"<div class='iit no'><div class=iitno>IIT FLAG — IIT COURSE NOT PITCHED in {e(where)}</div>{summary}"
                "<p>Next time: pitch the iHUB IIT Roorkee course, and always say iHUB with IIT Roorkee.</p></div>")
    if p["status"] == "CORRECT":
        return f"<div class='iit ok'><b>IIT pitch: correct</b> — iHUB said with IIT Roorkee every time.{summary}</div>"
    n = p["count"]
    head = f"IIT FLAG — IIT pitched wrongly: IIT Roorkee named without iHUB {n} time{'s' if n != 1 else ''}" if p["recorded"] else \
        "IIT FLAG — IIT Roorkee named without iHUB (details not recorded for this lead)"
    rows = "".join(f"<tr><td>{e(m['call'])}</td><td>&ldquo;{e(m['said'])}&rdquo;</td><td>{e(m['why'])}</td><td><b>{e(m['say_instead'])}</b></td></tr>"
                   for m in p["mistakes"])
    more = f"<p>{n - len(p['mistakes'])} more like these.</p>" if n > len(p["mistakes"]) else ""
    table = (f"<table><tr><th>Call</th><th>What you said</th><th>What is wrong</th><th>Say instead</th></tr>{rows}</table>{more}"
             if rows else "")
    return f"<div class='iit bad'><b>{head}</b>{summary}{table}</div>"


def short_html(result: dict) -> str:
    """The summary PDF's IIT cell."""
    p = of(result)
    if p["status"] == "NOT_PITCHED":
        return "<span class=red>NOT PITCHED</span>"
    if p["status"] == "CORRECT":
        return "✔ correct"
    n = f" ({p['count']}x)" if p["count"] else ""
    return f"<span class=red>✘ wrong{n}</span>"


def cell(result: dict) -> str:
    """The workbook's IIT Pitch cell."""
    p = of(result)
    if p["status"] == "NOT_PITCHED":
        return "NOT PITCHED" + (f" — {p['summary']}" if p["summary"] else "")
    if p["status"] == "CORRECT":
        return "Correct" + (f" — {p['summary']}" if p["summary"] else "")
    items = " | ".join(f"{m['call']}: said \"{m['said']}\" → say \"{m['say_instead']}\"" for m in p["mistakes"])
    return f"WRONG ({p['count']}x IIT Roorkee without iHUB)" + (f" — {items}" if items else "")


def team_line(rows: list[dict], caller: Callable[[dict], str]) -> str:
    """The team leaders' line in the summary PDF: leads where IIT was not pitched or pitched wrongly, and by whom."""
    out = []
    for st, what in (("NOT_PITCHED", "IIT course <span class=red>not pitched</span>"),
                     ("MISTAKES", "IIT pitched wrongly (IIT Roorkee without iHUB)")):
        rs = [r for r in rows if of(r["result"])["status"] == st]
        if rs:
            by = Counter(caller(r) for r in rs)
            out.append(f"{what} on {len(rs)} lead{'s' if len(rs) != 1 else ''} ({e(', '.join(f'{c} {k}' for c, k in by.most_common()))}).")
    return " ".join(out)
