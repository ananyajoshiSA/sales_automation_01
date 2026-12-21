import json
import os

from openpyxl import Workbook

from analytics.daily_plan import counselling, pdf
from analytics.daily_plan.common import Snap

USERS = [{"ID": "u1", "FirstName": "Asha", "LastName": "K"}, {"ID": "u2", "FirstName": "Ravi", "LastName": "S"}]
LEADS = [{"ProspectID": f"L{i}", "FirstName": f"Lead{i}", "Phone": f"+91-90000000{i:02d}", "OwnerIdName": "Asha K"} for i in range(1, 6)]


def call(user, lead, utc, dur, status="Answered", direction="outbound", disp="+918065990718"):
    return {"activity_id": f"{user}{lead}{utc}{disp}", "user_id": user, "lead_id": lead, "start_utc": utc, "status": status, "duration": dur,
            "direction": direction, "caller": {"u1": "Asha K", "u2": "Ravi S"}.get(user, "Other"), "display_number": disp, "recording_url": f"http://rec/{lead}"}


def snap(calls):
    return Snap({"users": USERS, "fetched_at": "2026-10-12T03:30:00+00:00", "leads": LEADS, "calls": calls, "zip_activities": []}, leader="Tara L")


CALLS = [call("u1", "L1", "2026-10-09 05:00:00", 300),                                    # counts: 60 s or more, answered
         call("u1", "L1", "2026-10-09 05:00:00", 300, disp="+91-8065990718"),             # the same call logged twice: counted once
         call("u2", "L2", "2026-10-09 06:00:00", 59),                                     # too short
         call("u2", "L2", "2026-10-09 07:00:00", 400, status="NotAnswered"),              # not answered
         call("u1", "L3", "2026-10-08 05:00:00", 500),                                    # before the window
         call("u2", "L4", "2026-10-11 05:00:00", 200, direction="inbound"),               # the weekend counts
         call("u9", "L5", "2026-10-09 05:00:00", 500)]                                    # not a team user


def test_target_calls_keep_answered_team_calls_of_a_minute_or_more_once():
    got = counselling.target_calls(snap(CALLS), "2026-10-09")
    assert sorted(got) == ["L1", "L4"] and len(got["L1"]) == 1


def test_prepare_writes_batches_for_leads_with_a_dossier_and_counts_the_rest(tmp_path):
    dossiers, out = tmp_path / "d", tmp_path / "counsel"
    dossiers.mkdir()
    (dossiers / "L1.txt").write_text("LEAD Lead1")
    info = counselling.prepare(snap(CALLS), "2026-10-09", str(dossiers), str(out), batches=5)
    assert (info["calls"], info["read_calls"], info["not_read_calls"], info["not_read_leads"], len(info["batches"])) == (2, 1, 1, 1, 1)
    line = open(info["batches"][0]).read().strip()
    path, calls = line.split("\t")
    assert path.endswith("L1.txt") and calls.startswith("Fri 09 Oct 10:30 out 300s by Asha K")
    assert json.load(open(out / "no_dossier.json")) and json.load(open(out / "info.json"))["since"] == "2026-10-09"


def row(lead, caller, verdict, call_time="Fri 09 Oct 10:30", **kw):
    r = counselling.DEFAULTS | {"lead_id": lead, "lead_name": f"Name {lead}", "phone": "+91-9000000001", "owner": "Asha K", "caller": caller, "call_time": call_time, "talk_s": 300,
         "verdict": verdict, "profiling": "none", "goal": "none", "pain": "none", "pitch_quote": "the fee is 70,000", "coaching_note": "Ask the goal first."}
    return r | kw


def test_load_drops_repeats_bad_lines_and_unknown_verdicts(tmp_path):
    f = tmp_path / "out_00.jsonl"
    good = row("L1", "Asha K", "skipped")
    f.write_text("\n".join([json.dumps(good), json.dumps(good), "not json", json.dumps({"lead_id": "L2"}),
                            json.dumps(row("L3", "Asha K", "maybe"))]))
    rows = counselling.load(str(tmp_path))
    assert [r["lead_id"] for r in rows] == ["L1", "L3"] and rows[1]["verdict"] == "not_judged" and rows[0]["rec"] == ""


def test_attach_recordings_matches_on_lead_and_call_time():
    s = snap(CALLS)
    rows = [row("L1", "Asha K", "skipped", call_time="Fri 09 Oct 10:30")]
    counselling.attach_recordings(rows, s)
    assert rows[0]["rec"] == "http://rec/L1"


ROWS = [row("L1", "Asha K", "skipped", profiling="none", goal="none", pain="partial", phone="+91-9000000011"),
        row("L2", "Asha K", "partial", profiling="done", goal="none", pain="none"),
        row("L3", "Ravi S", "followed", profiling="done", goal="done", pain="done"),
        row("L4", "Ravi S", "not_judged", talk_s=900, coaching_note="Zipteams: price discussed"),
        row("L5", "Ravi S", "no_pitch")]


def test_summary_counts_judged_calls_and_the_share_not_followed():
    S = counselling.summary(ROWS)
    assert S["team"]["judged"] == 3 and S["team"]["pct"] == 67 and S["team"]["not_judged"] == 1 and S["team"]["total"] == 5
    assert list(S["callers"]) == ["Asha K", "Ravi S"] and S["callers"]["Asha K"]["pct"] == 100 and S["callers"]["Ravi S"]["pct"] == 0


def test_section_lists_skipped_calls_with_the_mobile_number_and_what_was_missed():
    sec = counselling.section(ROWS, {"not_read_calls": 2, "not_read_leads": 1}, "Friday 9 Oct")
    body = sec["body"]
    assert "2 of 3" in body and "Name L1" in body and "+91-9000000011" in body
    assert "Profiling missed; Goal setting missed; Pain points weak" in body
    assert "2 calls on 1 leads outside the prepared lead list were not read" in body and "Zipteams: price discussed" in body
    assert "Name L3" not in body  # a call that followed the order is not an action item
    assert counselling.section([], {}, "x")["body"].count("No call with a course or price pitch could be read") == 1


def test_workbook_gets_action_caller_and_listen_sheets_with_mobile_numbers():
    wb = Workbook()
    counselling.add_sheets(wb, ROWS)
    assert wb.sheetnames[1:] == ["Counselling - action", "Counselling - by caller", "Counselling - listen"]
    act = [[c.value for c in r] for r in wb["Counselling - action"].iter_rows(min_row=3)]
    assert [r[0] for r in act] == ["skipped", "partial"] and act[0][3] == "+91-9000000011"
    assert wb["Counselling - listen"]["B3"].value == "Name L4"


def test_pdf_numbers_sections_with_and_without_the_counselling_section(tmp_path):
    C = {"leader": "Tara L", "review": {"day_label": "Fri 9 Oct", "title": "T", "headline": "h", "before_label": "b", "scorecard": [], "followed": [],
         "callers": [], "prev_priority": [], "missed": [], "talking": []}, "pdf_title": "t", "cover_kicker": "k", "cover_h1": "h", "cover_sub": "s",
         "tiles": [], "contents": [], "data_note": "d", "priority_intro": "i", "priority": [], "priority_groups": [], "checks": [], "huddle": "x",
         "feedback": [], "lessons": {"worked": [], "count": "c", "didnt": [], "plan_wrong": []}, "changes": [], "numbers_table": [], "hours_note": "n",
         "hours": [], "ab_rules": [], "excluded_note": "e", "overview_note": "o", "owner_order": [], "slots": {}}
    R = {"by_owner": {}}
    base = pdf.html_doc(R, C)
    assert "<h2>2. Tara: your priority leads" in base and "Counselling check" not in base
    C["counselling"] = counselling.section(ROWS, {}, "Friday 9 Oct")
    with_c = pdf.html_doc(R, C)
    assert "<h2>2. Counselling check" in with_c and "<h2>3. Tara: your priority leads" in with_c and "<h2>10. Team overview" in with_c
