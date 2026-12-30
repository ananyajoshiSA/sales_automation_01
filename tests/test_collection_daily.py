import json
import os
from datetime import date, datetime, timezone

import pytest
from openpyxl import load_workbook

from analytics.collection_daily import facts, morning
from analytics.collection_daily.__main__ import judged_on
from integrations.timeutil import IST


def ist(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=IST)


def call(t, answered=True, dur=200, out=True):
    return {"t": ist(t), "answered": answered, "dur": dur, "out": out, "team": True}


def form(t, due):
    return {"t": ist(t), "due": ist(due) if due else None, "status": "", "note": ""}


def test_deadline_is_end_of_calling_day_two_days_on():
    assert facts.deadline_of(ist("2026-11-16 10:00")) == ist("2026-11-18 20:00")
    assert facts.deadline_of(ist("2026-11-16 23:30")) == ist("2026-11-18 20:00")


def test_allocation_is_last_owner_change_to_the_caller():
    lead = {"caller": "Ankita", "assigned": ist("2026-11-15 09:00")}
    utc = lambda s: ist(s).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    acts = [{"EventCode": 3001, "CreatedOn": utc("2026-11-15 09:00"), "Data": [{"Key": "CurrentOwner", "Value": "Ravi"}]},
            {"EventCode": 3001, "CreatedOn": utc("2026-11-16 12:00"), "Data": [{"Key": "CurrentOwner", "Value": "Ankita"}]}]
    start = ist("2026-11-14 00:00")
    assert facts.allocation(lead, acts, start) == ist("2026-11-16 12:00")
    assert facts.allocation(lead, [], start) == lead["assigned"]


def test_follow_ups_only_after_an_answered_call_and_kept_within_two_hours():
    lead = {"calls": [call("2026-11-16 10:00", dur=60), call("2026-11-17 15:10"), call("2026-11-16 18:00", answered=False)],
            "forms": [form("2026-11-16 10:05", "2026-11-17 15:00"),      # after a pick-up, kept by the 15:10 dial
                      form("2026-11-16 10:06", "2026-11-16 10:10"),      # "call back now" default: not a follow-up
                      form("2026-11-16 18:01", "2026-11-17 11:00"),      # after an unanswered dial: not a follow-up
                      form("2026-11-16 10:07", "2026-11-17 19:00")]}     # due after the cut: not due yet
    fu = facts.follow_ups(lead, ist("2026-11-17 18:00"))
    assert [(f["due"], f["kept"]) for f in fu] == [(ist("2026-11-17 15:00"), True), (ist("2026-11-17 19:00"), None)]
    fu = facts.follow_ups({**lead, "calls": lead["calls"][:1]}, ist("2026-11-17 18:00"))
    assert fu[0]["kept"] is False


def open_lead(lid, caller="Ankita", real=1, **kw):
    base = {"lead_id": lid, "side": "Mayur", "phone": "9" + lid.rjust(9, "0"), "name": "", "caller": caller, "tl": "Sonal", "ad": "Sahil",
            "bootcamp": "US Accounting", "day": 1, "enrolled": False, "dropped": False, "real_talks": real,
            "deadline": ist("2026-11-16 20:00"), "due48": real == 0, "met48": real > 0, "first_pickup": None,
            "next_follow_up": None, "follow_ups": [], "unreturned_calls": [], "last_real": ist("2026-11-15 12:00") if real else None,
            "dials": 4, "dial_days": 2}
    return base | kw


def test_a_lead_on_two_bootcamp_lists_is_checked_on_its_most_real_talks():
    a, b = open_lead("1", real=0), open_lead("1", real=2)
    rows = morning.plan([a, b], {"1": {"status": "connected"}}, date(2026, 11, 18))
    assert len(rows) == 2
    with pytest.raises(ValueError):
        morning.plan([open_lead("1", real=0)], {"1": {"status": "connected"}}, date(2026, 11, 18))


def test_order_of_groups_and_one_place_per_lead():
    day = date(2026, 11, 18)
    leads = [open_lead("1", real=2), open_lead("2", real=0), open_lead("3", real=1, next_follow_up=ist("2026-11-18 12:00")),
             open_lead("4", real=1), open_lead("5", real=1), open_lead("6", real=1), open_lead("7", real=1, enrolled=True),
             open_lead("8", real=1, unreturned_calls=[ist("2026-11-17 19:00")])]
    judged = {"1": {"status": "cold"}, "2": {"status": "callback"}, "3": {"status": "hot"}, "4": {"status": "counsel"},
              "5": {"status": "hot", "waiting_until": "2026-11-25"}, "6": {"status": "connected", "followup_at": "2026-11-18 16:30"},
              "8": {"status": "connected"}}
    leads += [open_lead("9", real=0, deadline=ist("2026-11-17 20:00")), open_lead("10", real=0, deadline=ist("2026-11-18 20:00")),
              open_lead("11", real=0)]
    judged |= {"9": {"status": "notconnected"}, "10": {"status": "callback"}, "11": {"status": "notconnected"}}
    rows = morning.plan(leads, judged, day)
    got = [(l["lead_id"], p["group"]) for l, _, p in rows]
    # 2 and 11 missed their 48 hours on 16 Nov, before yesterday: out of the race, into their status group
    assert got == [("3", 1), ("6", 1), ("8", 1), ("9", 2), ("10", 2), ("4", 4), ("2", 5), ("11", 7), ("1", 8), ("5", 9)]
    assert rows[3][2]["why"].startswith("48 h missed") and rows[4][2]["why"].startswith("Needs a real talk by")
    assert rows[6][2]["why"] == "No real talk yet; 48 h missed 16 Nov"


def test_grade_must_fit_the_calls():
    with pytest.raises(ValueError):
        morning.plan([open_lead("1", real=0)], {"1": {"status": "hot"}}, date(2026, 11, 18))
    with pytest.raises(ValueError):
        morning.plan([open_lead("1", real=2)], {"1": {"status": "callback"}}, date(2026, 11, 18))
    with pytest.raises(ValueError):
        morning.plan([open_lead("1")], {}, date(2026, 11, 18))


def test_build_writes_one_workbook_per_team_and_the_plan(tmp_path):
    leads = [open_lead("1"), open_lead("2", caller="Ravi", real=0, deadline=ist("2026-11-18 20:00")),
             open_lead("3", caller="Shweta", side="Puja / Anmol", tl="Aditya", ad="Anmol")]
    judged = {"1": {"status": "hot", "payment": "Card EMI · Sat 21 Nov"}, "2": {"status": "notconnected"}, "3": {"status": "connected"}}
    leads = [l | {"allocated": ist("2026-11-14 10:00")} for l in leads]
    books, saved = morning.build(leads, judged, date(2026, 11, 18), ist("2026-11-17 21:00"), str(tmp_path))
    assert [os.path.basename(b) for b in books] == ["Bootcamp collections call list - Mayur's team - Wed 18 Nov 2026.xlsx",
                                                    "Bootcamp collections call list - Anmol's team - Wed 18 Nov 2026.xlsx"]
    mayur, anmol = (load_workbook(b) for b in books)
    assert mayur.sheetnames == ["Team summary", "How to use", "Ankita", "Ravi"]
    assert anmol.sheetnames == ["Team summary", "How to use", "Shweta"]
    assert mayur["Ankita"].cell(row=5, column=6).value == "Lead details"
    assert mayur["Ankita"].row_dimensions[6].height == 62.5
    assert mayur["Ankita"].cell(row=6, column=6).value.splitlines() == [
        "Bootcamp: US Accounting · D1", "Status: Hot", "48-hour deadline: done in time", "Last real talk: 15 Nov",
        "Payment: Card EMI · Sat 21 Nov"]
    assert "Mayur's team" in mayur["Team summary"].cell(row=1, column=1).value
    summary = [v for row in mayur["Team summary"].iter_rows(values_only=True) for v in row if v]
    assert "Score: real talk within 48 hours (%)" in summary and "1. Follow-ups due today or missed" in summary
    assert json.load(open(saved))["leads"]["2"]["group"] == 2


def test_latest_grade_made_by_the_read_day(tmp_path):
    p = tmp_path / "j.json"
    p.write_text(json.dumps({"1": {"2026-11-16": {"status": "connected"}, "2026-11-17": {"status": "hot"},
                                   "2026-11-18": {"status": "cold"}}}))
    assert judged_on(str(p), date(2026, 11, 17)) == {"1": {"status": "hot"}}
    assert judged_on(str(p), date(2026, 11, 18)) == {"1": {"status": "cold"}}


def test_note_html_read_as_text():
    from analytics.collection_daily.timelines import text
    raw = '<div style="x"><h3>Summary</h3><p>Loan &amp; EMI</p><br/><ul><li>Docs by Thu</li></ul></div>'
    assert text(raw) == "Summary / Loan & EMI / Docs by Thu"


def test_merge_checks_grades_and_lists_the_ungraded(tmp_path):
    from analytics.collection_daily.__main__ import merge
    (tmp_path / "grade").mkdir()
    (tmp_path / "grade" / "out0.json").write_text(json.dumps({"1": {"status": "hot"}, "x": {"status": "cold"}}))
    added, missing = merge(str(tmp_path), "2026-11-17", [open_lead("1"), open_lead("2")])
    assert (added, missing) == (1, ["2"])
    assert json.load(open(tmp_path / "judgements.json")) == {"1": {"2026-11-17": {"status": "hot"}}}
    (tmp_path / "grade" / "out0.json").write_text(json.dumps({"2": {"status": "hot"}}))
    with pytest.raises(ValueError):
        merge(str(tmp_path), "2026-11-17", [open_lead("2", real=0)])


def test_merge_checks_a_lead_on_two_lists_against_its_most_real_talks(tmp_path):
    from analytics.collection_daily.__main__ import merge
    (tmp_path / "grade").mkdir()
    both = [open_lead("1", real=1), open_lead("1", real=0)]  # the same lead on two bootcamp lists
    (tmp_path / "grade" / "out0.json").write_text(json.dumps({"1": {"status": "connected"}}))
    assert merge(str(tmp_path), "2026-12-27", both)[0] == 1
    (tmp_path / "grade" / "out0.json").write_text(json.dumps({"1": {"status": "notconnected"}}))
    with pytest.raises(ValueError):
        merge(str(tmp_path), "2026-12-27", both)


def test_cut_is_the_earliest_weekend_read(tmp_path):
    for name, tag, at in (("w1", "US Accounting Bootcamp Collection - 24th October'26", "2026-11-17 11:22:00"),
                          ("w2", "NCA Bootcamp Collection - 31st October'26", "2026-11-17 11:17:00")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "meta.json").write_text(json.dumps({"bootcamps": [tag], "fetched_at_utc": at}))
    assert [day for _, day in facts.weekends(str(tmp_path))] == ["2026-10-24", "2026-10-31"]
    assert facts.read_at(str(tmp_path)) == ist("2026-11-17 16:47")


def test_a_month_folder_with_two_bootcamp_days_keeps_both(tmp_path):
    # 15 Dec 2026: the December folder gained the 12 Dec bootcamps and was dropped, 5 Dec leads and all
    (tmp_path / "w6").mkdir()
    (tmp_path / "w6" / "meta.json").write_text(json.dumps({"fetched_at_utc": "2026-12-15 02:27:24", "bootcamps": [
        "US Accounting Bootcamp Collection - 5th December'26", "Strategic HR Bootcamp Collection - 12th December'26",
        "Women AI Bootcamp Collections - 5th December'26"]}))
    d = str(tmp_path / "w6")
    assert facts.weekends(str(tmp_path)) == [(d, "2026-12-05"), (d, "2026-12-12")]
    assert (facts.read_at(str(tmp_path)) - ist("2026-12-15 07:57")).total_seconds() == 24


def test_a_bootcamp_tag_without_a_date_stops_the_run(tmp_path):
    (tmp_path / "w6").mkdir()
    (tmp_path / "w6" / "meta.json").write_text(json.dumps({"bootcamps": [
        "US Accounting Bootcamp Collection - 5th December'26", "Bootcamp Collection - no date"]}))
    with pytest.raises(SystemExit, match="no date"):
        facts.weekends(str(tmp_path))


def test_a_week_without_pick_up_despite_calls_turns_cold():
    cut = ist("2026-11-17 20:00")
    calls = [call(f"2026-11-{d} {h}:00", answered=False) for d in range(10, 18) for h in (11, 16)]
    rows = morning.plan([open_lead("1", real=1, calls=calls)], {"1": {"status": "hot"}}, date(2026, 11, 18), cut)
    l, j, p = rows[0]
    assert (j["status"], p["group"]) == ("cold", 8) and p["why"].startswith("Was Hot; no pick-up since")


def test_a_follow_up_already_dialled_today_leaves_group_one():
    day = date(2026, 11, 18)
    due = ist("2026-11-18 10:00")
    kept = open_lead("1", next_follow_up=due, last_dial=ist("2026-11-18 10:05"))
    open_ = open_lead("2", next_follow_up=due, last_dial=ist("2026-11-17 15:00"))
    rows = morning.plan([kept, open_], {"1": {"status": "hot"}, "2": {"status": "hot"}}, day)
    assert [(l["lead_id"], p["group"]) for l, _, p in rows] == [("2", 1), ("1", 3)]


def test_numbers_whose_real_talk_has_no_saved_transcript(tmp_path):
    from analytics.collection_daily.timelines import without_transcript
    talk = {"id": "a1", "t": ist("2026-11-17 11:14"), "answered": True, "dur": 423, "out": True}
    lead = open_lead("1", phone="+91-9000000001", calls=[talk])
    rec = {"start_time": "2026-11-17T05:44:00.000Z", "end_time": "2026-11-17T05:51:03.000Z", "call_duration": 423,
           "transcript": {"text": "balance payment by card"}}
    (tmp_path / "919000000001.json").write_text(json.dumps({"sales_call": []}))  # read before Salesa had written it
    assert without_transcript([lead], [str(tmp_path)], ist("2026-11-18 12:00")) == ["+91-9000000001"]
    (tmp_path / "919000000001.json").write_text(json.dumps({"sales_call": [rec]}))
    assert without_transcript([lead], [str(tmp_path)], ist("2026-11-18 12:00")) == []


def test_transcripts_read_before_the_data_are_read_again(tmp_path, monkeypatch):
    from analytics.collection_daily import timelines
    asked = []

    class Fake:
        def __init__(self, **kw):
            pass

        def search_raw(self, nums):
            asked.append(list(nums))
            return {n: {"sales_call": []} for n in nums}
    monkeypatch.setattr(timelines, "TranscriptClient", Fake)
    old = tmp_path / "919000000001.json"
    old.write_text("{}")
    os.utime(old, (ist("2026-11-17 17:00").timestamp(),) * 2)
    assert timelines.fetch_transcripts(str(tmp_path), ["+91-9000000001"]) == (0, 0)  # saved copy kept
    assert timelines.fetch_transcripts(str(tmp_path), ["+91-9000000001"], fresh_after=ist("2026-11-18 12:00")) == (1, 0)
    assert timelines.fetch_transcripts(str(tmp_path), ["+91-9000000001"], fresh_after=ist("2026-11-18 12:00")) == (0, 0)
    assert len(asked) == 1


def test_caller_sheet_ends_at_calls_so_far(tmp_path):
    leads = [open_lead("1") | {"allocated": ist("2026-11-14 10:00")}]
    books, _ = morning.build(leads, {"1": {"status": "hot"}}, date(2026, 11, 18), ist("2026-11-17 21:00"), str(tmp_path))
    ws = load_workbook(books[0])["Ankita"]
    assert [c.value for c in ws[5] if c.value][-1] == "Calls so far (calls / days)" and ws.max_column == 8


def test_one_caller_sample_leaves_the_plan_alone(tmp_path):
    leads = [l | {"allocated": ist("2026-11-14 10:00")} for l in (open_lead("1"), open_lead("2", caller="Ravi"))]
    judged = {"1": {"status": "hot"}, "2": {"status": "connected"}}
    books, saved = morning.build(leads, judged, date(2026, 11, 18), ist("2026-11-17 21:00"), str(tmp_path), caller="Ravi")
    assert saved is None and [os.path.basename(b) for b in books] == ["Bootcamp collections call list - Ravi - Wed 18 Nov 2026.xlsx"]
    assert load_workbook(books[0]).sheetnames == ["Team summary", "How to use", "Ravi"]
    assert not list(tmp_path.glob("plan_*.json"))


def test_last_talk_uses_the_readers_dated_text():
    l = open_lead("1")
    got = morning.details(l, {"status": "hot", "last_talk": "17 Nov: card EMI chosen"}, {"why": ""})
    assert "Last real talk: 17 Nov: card EMI chosen" in got.splitlines()


def test_iit_pitch_column(tmp_path):
    leads = [l | {"allocated": ist("2026-11-14 10:00")} for l in (open_lead("1"), open_lead("2"))]
    judged = {"1": {"status": "hot", "iit_pitch": "Pitched 16 Nov: declined, budget"}, "2": {"status": "hot"}}
    books, _ = morning.build(leads, judged, date(2026, 11, 18), ist("2026-11-17 21:00"), str(tmp_path))
    ws = load_workbook(books[0])["Ankita"]
    assert ws.cell(row=5, column=7).value == "IIT Pitch"
    assert [ws.cell(row=r, column=7).value for r in (6, 7)] == ["Pitched 16 Nov: declined, budget", "Not read yet"]


def test_a_notes_tab_entry_saying_loan_done_enrols():
    notes = [{"t": "2026-11-18 09:30:00", "text": "Loan done by Fibe"}, {"t": "2026-11-18 08:00:00", "text": "after loan done, send portal"}]
    assert facts.note_loan_done(notes, ist("2026-11-18 20:00")) == datetime(2026, 11, 18, 9, 30, tzinfo=timezone.utc)
    assert facts.note_loan_done(notes, ist("2026-11-18 14:00")) is None  # 09:30 UTC is 15:00 IST


def test_community_lead_details_show_the_batch_and_booking_date():
    l = open_lead("1", community=True, bootcamp="Independent Director G88–89", booked_on=date(2026, 11, 7))
    got = morning.details(l, {"status": "hot"}, {"why": ""}).splitlines()
    assert got[0] == "Community batch: Independent Director G88–89 · booked 07 Nov"


def test_one_team_build_keeps_the_other_teams_plan(tmp_path):
    a = open_lead("1") | {"allocated": ist("2026-11-14 10:00")}
    b = open_lead("2", side="Puja / Anmol", caller="Shweta", tl="Aditya", ad="Anmol") | {"allocated": ist("2026-11-14 10:00")}
    judged = {"1": {"status": "hot"}, "2": {"status": "hot"}}
    morning.build([b], judged, date(2026, 11, 18), ist("2026-11-17 21:00"), str(tmp_path))
    _, saved = morning.build([a], judged, date(2026, 11, 18), ist("2026-11-17 21:00"), str(tmp_path))
    assert set(json.load(open(saved))["leads"]) == {"1", "2"}


def test_mayur_enrolments_come_from_the_sheet_or_leadsquared():
    from datetime import datetime as dt
    from analytics.collection_daily.enrolments import apply, payments, read_csv
    text = ("Date,Team Name,Couseller Name,Student Name ,Contact No,Email Id,Course name,Enrollment,"
            "Financial status (LawSikho/Bajaj/Credence/Eduvanz),Revenue Collected\n"
            '25/11/2026,Changemakers,Kanika Verma,A,919876543210,a@x,"Bootcamp | US Accounting - November 14, November 15, 2026",'
            'Bootcamp collections - balance payments,Amount received from PayU,"54,000"\n'
            '24/11/2026,Changemakers,Kanika Verma,B,9876500000,b@x,"Bootcamp | US Accounting - November 14, November 15, 2026",'
            "Bootcamp collections - balance payments,Booking fees,3000\n"
            '20/11/2026,Changemakers,Aisha Sami,C,9876511111,c@x,"Community: AI FOR LEGAL - Group 31, (15th November, 2026)",'
            "Community Collections - balance payments,1st installment,20000\n"
            '20/11/2026,Changemakers,Aisha Sami,D,9876522222,d@x,"iHUB IIT course",New enrollment,1st installment,20000\n')
    pays = payments(read_csv(text))
    assert [p["phone"] for p in pays] == ["9876543210", "9876511111"]  # booking fee and new sale left out
    cut = dt(2026, 11, 26, 8, 30, tzinfo=IST)
    lsq_at = dt(2026, 11, 19, 15, 0, tzinfo=IST)
    lead = lambda i, phone, **k: {"lead_id": i, "side": "Mayur", "phone": phone, "bootcamp_day": "2026-11-14", "enrolled": False,
                                  "enrolled_at": None, "dropped": True, **k}
    leads = [lead("sheet", "+91-9876543210"), lead("fee", "9876500000"), lead("comm", "9876511111", community=True),
             lead("lsq", "9876533333", enrolled=True, enrolled_at=lsq_at),
             {**lead("anmol", "9876543210"), "side": "Puja / Anmol"}]
    diff = apply(leads, pays, cut)
    by = {l["lead_id"]: l for l in leads}
    assert by["sheet"]["enrolled"] and by["sheet"]["enrolled_at"] == dt(2026, 11, 25, 12, 0, tzinfo=IST) and not by["sheet"]["dropped"]
    assert not by["fee"]["enrolled"] and by["comm"]["enrolled"]
    assert by["lsq"]["enrolled"] and by["lsq"]["enrolled_at"] == lsq_at      # LeadSquared still counts
    assert not by["anmol"]["enrolled"]                                        # Anmol's team: LeadSquared only
    assert diff == {"sheet_only": ["sheet", "comm"], "lsq_only": ["lsq"]}


def test_caller_trend_counts_and_shortfalls():
    from collections import Counter
    from datetime import date as d_, datetime as dt
    from analytics.collection_daily.caller_trend import per_day, period_stats, shortfalls
    t = lambda day, h, m=0: dt(2026, 11, day, h, m, tzinfo=IST)
    call = lambda when, out=True, answered=True, dur=200, by="Asha", status="Answered": \
        {"t": when, "out": out, "answered": answered, "dur": dur, "by": by, "status": status}
    a = {"lead_id": "a", "caller": "Asha", "calls": [call(t(12, 10)), call(t(12, 11), answered=False, status="NotAnswered"),
                                                    call(t(12, 12), out=False, answered=False),       # missed, called back 12:30
                                                    call(t(12, 12, 30)), call(t(13, 15), out=False, answered=False),  # never returned
                                                    call(t(20, 10))],                                 # after the period
         "follow_ups": [{"set_at": t(12, 10, 5), "due": t(13, 11), "kept": False}]}
    b = {"lead_id": "b", "caller": "Asha", "calls": [call(t(13, 9))], "follow_ups": []}
    s = period_stats([a, b], d_(2026, 11, 12), d_(2026, 11, 18))["Asha"]
    assert (s["dials"], s["days"], s["lead_days"], s["real"], s["missed"], s["returned"], s["fu_saved"], s["fu_due"], s["fu_kept"]) == \
        (4, 2, 2, 3, 2, 1, 1, 1, 0)
    assert s["talks_saved"] == 1  # only the 10:00 talk was followed by a saved next call time
    assert per_day(s) == (2.0, 1.0)
    assert shortfalls(Counter(dials=60, lead_days=30, days=6), 20, 9) == \
        ["Made 10 calls a day to 5 different leads; the team's middle caller made 20 calls to 9 leads."]
    assert shortfalls(Counter(dials=60, days=6, failed=30), 20, 9)[0].startswith("Dialer problem")
    assert shortfalls(Counter(dials=200, lead_days=100, days=5, missed=10, returned=3, fu_due=6, fu_kept=2, real=30, talks_saved=2), 40, 20) == \
        ["Made 2 of 6 follow-ups at the time saved in LeadSquared.", "Called back 3 of 10 missed calls from leads the same day."]
    from analytics.collection_daily.caller_trend import saves_none
    assert saves_none(Counter(real=30, talks_saved=2)) and not saves_none(Counter(real=30, talks_saved=5))
    assert not saves_none(Counter(real=10, talks_saved=0))  # too few talks to tell


def test_caller_trend_leaves_out_days_on_leave():
    from datetime import date as d_, datetime as dt
    from analytics.collection_daily.caller_trend import on_leave, period_stats, shortfalls
    t = lambda day, h: dt(2026, 11, day, h, tzinfo=IST)
    call = lambda when, out=True, answered=True: {"t": when, "out": out, "answered": answered, "dur": 200, "by": "Ayush", "status": "Answered"}
    lead = {"lead_id": "a", "caller": "Ayush", "calls": [call(t(13, 10)), call(t(16, 10), out=False, answered=False)], "follow_ups": []}
    leave = {"Ayush": [(d_(2026, 11, 15), d_(2026, 12, 6))]}
    assert on_leave(leave, "Ayush", d_(2026, 11, 15)) and not on_leave(leave, "Ayush", d_(2026, 11, 14))
    s = period_stats([lead], d_(2026, 11, 12), d_(2026, 11, 25), leave)["Ayush"]
    assert (s["days"], s["missed"], s["leave_days"]) == (1, 0, 11)  # the missed call on 16 Nov falls in the leave
    assert shortfalls(s, 35, 17) == []                              # one working day: not judged


def test_caller_talks_plain_reasons():
    from collections import defaultdict
    from datetime import date as d_, timedelta
    from analytics.collection_daily.caller_talks import good, problems
    work = [d_(2026, 11, 16) + timedelta(k) for k in (0, 1, 2, 3, 4)]
    base = dict(caller="Asha", tl="T", work=work, calls=defaultdict(int, {d: 30 for d in work}),
                leads=defaultdict(set, {d: set(range(12)) for d in work}), talks=40, saved=0, missed=10, late=2, never=0,
                due=0, made=0, d48=10, met48=10, open=20, stale=0, since=d_(2026, 11, 22), enrolled=5, leave=False)
    assert problems(base) == []                                   # never saving alone does not list a caller
    one_off = {**base, "calls": defaultdict(int, {d: (0 if d == work[0] else 30) for d in work})}
    assert problems(one_off) == []                                # one quiet day may be a day off
    late = {**base, "late": 6, "never": 1, "d48": 10, "met48": 6}
    assert problems(late) == [
        "When leads called and the call was missed, they were not called back the same day 6 times (of 10); 1 of these leads was never called back.",
        "4 of 10 new leads did not get a real talk (2 minutes or more) within 48 hours.",
        "Does not save the next call time in LeadSquared after a talk (0 after 40 talks), so the team leader cannot see the coming follow-ups in LeadSquared."]
    thin = {**base, "leads": defaultdict(set, {d: set(range(4)) for d in work}), "stale": 3}
    assert problems(thin)[:2] == ["On 5 of 5 working days called only 4 of the 20 open leads.",
                                  "3 open leads were not called on any of the last 3 days (23–25 Nov)."]
    assert problems({**base, "open": 8, "leads": defaultdict(set)}) == []   # a small book is not judged on calls
    assert good(base) == "Calls every working day, enrolled 5 leads in this period, talked to 10 of 10 new leads within 48 hours."


def test_agreed_follow_ups_fill_in_where_leadsquared_has_none():
    from datetime import datetime as dt
    from analytics.collection_daily.facts import agreed_follow_ups, team_cover
    t = lambda day, h, m=0: dt(2026, 11, day, h, m, tzinfo=IST)
    call = lambda when, out=True, answered=True: {"t": when, "out": out, "answered": answered}
    lead = {"calls": [call(t(20, 15)), call(t(23, 11, 30)), call(t(24, 16)), call(t(25, 15)), call(t(28, 9, 40), answered=False)],
            "follow_ups": [{"set_at": t(24, 16, 5), "due": t(25, 12), "kept": False, "source": "lsq"}]}
    history = {"2026-11-21": {"followup_at": "2026-11-23 11:00"},   # agreed on the 20 Nov talk, dialled 11:30: kept
               "2026-11-25": {"followup_at": "2026-11-25 12:30"},   # LeadSquared already holds 25 Nov 12:00 for that talk
               "2026-11-26": {"followup_at": "2026-11-27 11:00"},   # no dial on 27 Nov: missed
               "2026-11-27": {"followup_at": "2026-11-28 11:00"}}   # dialled 9:40 that day, before 11:00: kept
    got = agreed_follow_ups(lead, history, t(28, 21))
    assert [(f["due"], f["kept"], f["source"], f["set_at"]) for f in got] == [(t(23, 11), True, "talk", t(20, 15)),
                                                                              (t(27, 11), False, "talk", t(25, 15)),
                                                                              (t(28, 11), True, "talk", t(25, 15))]
    assert agreed_follow_ups(lead, history, t(27, 19))[1]["kept"] is None  # the day is not over
    leads = [{"caller": "Himanshi", "tl": "Ayush", "ad": "Sahil"}, {"caller": "Vedahi", "tl": "Sonal", "ad": "Sahil2"}]
    team_cover(leads, {"Himanshi": {"tl": "Sonal", "from": "2026-11-15", "to": "2026-12-06"}}, t(27, 8))
    assert (leads[0]["tl"], leads[0]["ad"]) == ("Sonal", "Sahil2")


def test_tasks_line_reads_due_times_as_utc():
    from datetime import datetime as dt
    from analytics.collection_daily.timelines import tasks_line
    cut = dt(2026, 11, 28, 8, 16, tzinfo=IST)
    tasks = [{"name": "Call back", "due": "2026-11-28 08:30:00.000", "done": False, "note": ""},
             {"name": "Docs", "due": "2026-11-27 05:30:00.000", "done": False, "note": "bank statement"},
             {"name": "Old", "due": "2026-11-20 06:30:00.000", "done": True, "note": ""}]
    line = tasks_line(tasks, cut)
    assert "Call back · due" in line and "14:00" in line and "· open" in line          # 08:30 UTC = 14:00 IST
    assert "Docs · due" in line and "11:00" in line and "open, overdue · bank statement" in line
    assert "Old · due" in line and "· done" in line
    assert tasks_line([], cut) == "none"


def test_collection_month_is_the_latest_bootcamps_month(tmp_path):
    import json as js
    from datetime import date as d_
    from analytics.collection_daily.facts import collection_month
    for name, tag in (("w1", "Global Academic Writers Bootcamp Collection - 24th October'26"),
                      ("w5", "Patent Law & Analysis Bootcamp Collections - 28th November'26")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "meta.json").write_text(js.dumps({"bootcamps": [tag]}))
    assert collection_month(str(tmp_path)) == d_(2026, 11, 1)


def test_earlier_months_leads_go_last_in_each_callers_list(tmp_path):
    day = date(2026, 12, 3)
    leads = [open_lead("1", month="2026-11", earlier=True, next_follow_up=ist("2026-12-03 11:00")),  # a follow-up, but November's
             open_lead("2", month="2026-12", earlier=False), open_lead("3", month="2026-12", earlier=False, real=0,
                                                                       deadline=ist("2026-12-04 20:00"))]
    judged = {"1": {"status": "hot"}, "2": {"status": "connected"}, "3": {"status": "notconnected"}}
    rows = morning.plan(leads, judged, day)
    assert [l["lead_id"] for l, _, _ in rows] == ["3", "2", "1"]
    leads = [l | {"allocated": ist("2026-11-29 10:00")} for l in leads]
    books, saved = morning.build(leads, judged, day, ist("2026-12-03 08:55"), str(tmp_path))
    ws = load_workbook(books[0])["Ankita"]
    col = [ws.cell(row=r, column=1).value for r in range(6, 10)]
    assert col[:2] == [1, 2] and col[2].startswith("November leads still open (1)") and col[3] == 3
    assert json.load(open(saved))["leads"]["1"]["earlier"] is True


def test_lead_month_follows_the_pool_sheet_not_the_bootcamp_date():
    months = {"2026-10-24": "2026-11", "2026-11-21": "2026-11", "2026-11-28": "2026-12"}
    assert facts.month_of_bootcamp("2026-11-28", months) == "2026-12"
    assert facts.month_of_bootcamp("2026-10-24", months) == "2026-11"
    assert facts.month_of_bootcamp("2026-12-05", months) == "2026-12"  # not filed by the sheet yet: its own month


def test_enrolment_sheet_month_tabs_are_found_by_their_columns(tmp_path):
    # 4 Dec 2026: the team started December in "Changemaker" and moved November to "Changemaker - nov"
    from openpyxl import Workbook
    from analytics.collection_daily import enrolments
    head = ["Date", "Team Name", "Couseller Name", "Student Name", "Contact No", "Email Id", "Course name", "Enrollment",
            "Financial status (LawSikho/Bajaj/Credence/Eduvanz)", "Revenue Collected"]
    pay = lambda day, phone: [day, "T", "Caller", "S", phone, "e", "Community: Contract Drafting", "Community Collections - Balance Payments",
                              "Amount recovered in Lawsikho one shot", 56000]
    wb = Workbook()
    for title, rows in (("Changemaker", [pay(datetime(2026, 12, 1), "9000000001")]),
                        ("Changemaker - nov", [pay(datetime(2026, 11, 2), "9000000002"), ["Grand Total"]]),
                        ("Changemaker_Sep", [pay(datetime(2026, 9, 5), "9000000003")]), ("Notes", [["anything"]])):
        ws = wb.create_sheet(title)
        ws.append(head if title != "Notes" else ["x"])
        for r in rows:
            ws.append(r)
    del wb["Sheet"]
    os.makedirs(tmp_path / "enrol")
    wb.save(tmp_path / "enrol" / "mayur_enrolments.xlsx")
    got = sorted((p["phone"], p["day"]) for p in enrolments.load(str(tmp_path)))
    assert got == [("9000000001", date(2026, 12, 1)), ("9000000002", date(2026, 11, 2))]  # September's tab is out of scope


def test_refresh_regrades_late_synced_calls_and_grades_that_no_longer_fit(tmp_path, monkeypatch):
    from analytics.collection_daily import __main__ as cli
    late = {"id": "c2", **call("2026-12-07 11:09", dur=883)}
    old_calls = {"1": [{"id": "c1", **call("2026-12-06 10:00", answered=False)}], "2": [{"id": "c3", **call("2026-12-06 10:00")}]}
    monkeypatch.setattr(cli.facts, "read_at", lambda d: ist("2026-12-07 13:29"))
    monkeypatch.setattr(cli.facts, "collect", lambda d, cut, extras=False: [open_lead(k, calls=v) for k, v in old_calls.items()])
    p = tmp_path / "j.json"
    p.write_text(json.dumps({"1": {"2026-12-07": {"status": "notconnected"}}, "2": {"2026-12-07": {"status": "hot"}}}))
    now = [open_lead("1", real=1, calls=old_calls["1"] + [late]), open_lead("2", calls=old_calls["2"])]
    assert cli.regrade(now, str(p), ist("2026-12-08 09:10"), "prev") == {"1"}
    # without the previous run, only the grade that contradicts the calls is caught
    assert cli.regrade(now, str(p), ist("2026-12-08 09:10"), None) == {"1"}
    now[1]["calls"] = old_calls["2"] + [{"id": "c4", **call("2026-12-07 09:00", answered=False)}]
    assert cli.regrade(now, str(p), ist("2026-12-08 09:10"), "prev") == {"1", "2"}


def test_a_call_back_saved_for_after_the_calling_day_is_kept_by_a_call_the_next_day():
    from datetime import datetime as dt
    from analytics.collection_daily.facts import follow_ups
    t = lambda day, h, m=0: dt(2026, 12, day, h, m, tzinfo=IST)
    lead = {"calls": [{"t": t(14, 20, 11), "out": True, "answered": True}, {"t": t(15, 11, 49), "out": True, "answered": False}],
            "forms": [{"t": t(14, 20, 34), "due": t(14, 23), "note": "will share documents"}]}
    assert follow_ups(lead, t(15, 21)) == [{"set_at": t(14, 20, 34), "due": t(14, 23), "kept": True, "note": "will share documents"}]
    lead["calls"].pop()
    assert follow_ups(lead, t(15, 12))[0]["kept"] is None and follow_ups(lead, t(15, 21))[0]["kept"] is False


def test_a_monday_report_reviews_friday():
    from datetime import date
    from analytics.collection_daily.review import last_working_day
    assert last_working_day(date(2026, 12, 21)) == date(2026, 12, 18)  # Monday -> Friday
    assert last_working_day(date(2026, 12, 18)) == date(2026, 12, 17)  # Friday -> Thursday
    assert last_working_day(date(2026, 12, 20)) == date(2026, 12, 18)  # Sunday -> Friday
    assert last_working_day(date(2026, 12, 26)) == date(2026, 12, 24)  # Saturday 26 Dec is a working day; 25 Dec is off
    assert last_working_day(date(2026, 12, 28)) == date(2026, 12, 27)  # 26-31 Dec include the weekend
    assert last_working_day(date(2026, 12, 2)) == date(2026, 11, 30)   # 1 Dec was off


def test_plan_rows_leaves_out_a_lead_the_plan_keeps_under_the_other_team():
    from analytics.collection_daily.checks import plan_rows
    rows = {"a": {"status": "hot"}, "b": {"status": "cold"}}
    plan = {"a": {"side": "Mayur"}, "b": {"side": "Puja / Anmol"}, "c": {"side": "Mayur"}}
    mine, shared = plan_rows(rows, plan, "Puja / Anmol")
    assert set(mine) == {"b"} and shared == {"a"}
    mine, shared = plan_rows(rows, plan, "Mayur")
    assert set(mine) == {"a"} and shared == {"b"}
