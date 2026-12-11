import json
import os
from datetime import date, datetime, timezone

from openpyxl import Workbook, load_workbook

from analytics.collection_daily import extra, morning
from integrations.timeutil import IST


def ist(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=IST)


def utc(s):
    return ist(s).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def call_act(t, dur=200, by="Ritik Pathak", status="Answered"):
    note = f"Caller{{=}}{by}{{next}}Status{{=}}{status}{{next}}Duration{{=}}{dur}"
    return {"Id": f"c{t}", "EventCode": 22, "CreatedOn": utc(t), "ActivityFields": {"ActivityEvent_Note": note}}


TEAM = {"Shweta Pal": ("Puja / Anmol", "Anmol Gakhar", "Aditya Chugh"), "Arpita": ("Puja / Anmol", "Anmol Gakhar", "Nancy Bajaj"),
        "Anmol Gakhar": ("Puja / Anmol", "Anmol Gakhar", "(AD)")}
CUT = ist("2026-12-09 09:00")


def lead(kind="sales", owner="Ritik Pathak", course="Independent Director Bootcamp - 5th Dec'26", **kw):
    return {"ProspectID": "L1", "FirstName": "Asha", "LastName": "", "Phone": "+91-9876543210", "OwnerIdName": owner,
            "ProspectStage": "Call Back Later", "CreatedOn": utc("2026-11-20 10:00"), "mx_Assigned_On": utc("2026-12-08 11:00"),
            "mx_Enquired_Course": course, "kind": kind, "team": "calling"} | kw


def test_a_calling_team_lead_of_its_course_is_listed_under_anmol():
    l = extra.build(lead(), [call_act("2026-12-08 12:00")], CUT, TEAM)
    assert (l["side"], l["tl"], l["caller"], l["kind"]) == (extra.CALLING, "Anmol Gakhar", "Ritik Pathak", "sales")
    assert [c["dur"] for c in l["calls"]] == [200] and l["phone"] == "+91-9876543210"


def test_calling_team_leads_of_other_courses_are_counted_not_listed(tmp_path):
    other = lead(course="Academic Content Writer Bootcamp - 24th Oct'26")
    assert extra.build(other, [], CUT, TEAM) is None
    os.makedirs(tmp_path / "extra")
    json.dump([other, lead()], open(tmp_path / "extra" / "leads.json", "w"))
    assert extra.other_course_count(str(tmp_path)) == {"Ritik Pathak": 1}


def test_a_sales_lead_nobody_works_is_left_out():
    quiet = lead(owner="Arpita", team="nancy", **{"mx_Assigned_On": utc("2026-11-10 10:00")})
    assert extra.build(quiet, [call_act("2026-11-20 12:00", by="Arpita", status="NotAnswered", dur=0)], CUT, TEAM) is None
    # a real talk in the last 30 days keeps it on the list, under Nancy
    l = extra.build(quiet, [call_act("2026-11-20 12:00", by="Arpita")], CUT, TEAM)
    assert (l["side"], l["tl"]) == ("Puja / Anmol", "Nancy Bajaj")


def test_a_chatfail_lead_counts_from_the_sheet_and_its_owner_spelling_is_matched():
    sheet = {"phone": "9876543210", "type": "Failed Payment", "bootcamp": "Bootcamp | US Accounting - Nov 14, Nov 15",
             "date": "2026-12-01", "owner": "Shwetha Pal", "status": "Recovered", "amount": 0}
    l = extra.build(lead(kind="chatfail", owner="Someone Else", sheet=sheet),
                    [call_act("2026-11-25 12:00"), call_act("2026-12-02 12:00", by="Shweta Pal")], CUT, TEAM)
    assert (l["caller"], l["tl"]) == ("Shweta Pal", "Aditya Chugh")
    assert [c["t"] for c in l["calls"]] == [ist("2026-12-02 12:00")]  # from the sheet's date
    assert l["bootcamp"] == "Failed Payment · US Accounting" and l["enrolled_at"] == ist("2026-12-01 00:00")  # the sheet's Recovered


def test_only_untalked_extra_leads_without_notes_are_graded_without_a_reader():
    base = {"kind": "sales", "real_talks": 0, "enrolled": False, "dropped": False, "follow_ups": []}
    assert extra.auto_grade(base, False)["status"] == "notconnected"
    assert extra.auto_grade(base | {"follow_ups": [{"due": CUT}]}, False)["status"] == "callback"
    assert extra.auto_grade(base, True) is None
    assert extra.auto_grade(base | {"real_talks": 1}, False) is None
    assert extra.auto_grade(base | {"kind": "collection"}, False) is None


def open_lead(lid, caller="Shweta Pal", kind="collection", real=1, **kw):
    return {"lead_id": lid, "side": "Puja / Anmol", "phone": "9" + lid.rjust(9, "0"), "name": "", "caller": caller, "tl": "Aditya Chugh",
            "ad": "Anmol Gakhar", "bootcamp": "US Accounting", "day": 1, "enrolled": False, "dropped": False, "real_talks": real,
            "deadline": ist("2026-11-16 20:00"), "due48": real == 0, "met48": real > 0, "first_pickup": None, "next_follow_up": None,
            "follow_ups": [], "unreturned_calls": [], "last_real": ist("2026-12-05 12:00") if real else None, "dials": 4, "dial_days": 2,
            "kind": kind, "allocated": ist("2026-11-14 10:00"), "calls": []} | kw


def test_call_lists_keep_each_kind_in_its_own_section_and_the_tables_on_collection_leads(tmp_path):
    leads = [open_lead("1"), open_lead("2", kind="chatfail", bootcamp="Chat Leads · US Accounting"),
             open_lead("3", caller="Ritik Pathak", side=extra.CALLING, tl="Anmol Gakhar", kind="sales", bootcamp="Sales · ID")]
    judged = {k: {"status": "hot"} for k in ("1", "2", "3")}
    books, saved = morning.build(leads, judged, date(2026, 12, 10), ist("2026-12-10 07:00"), str(tmp_path))
    assert [os.path.basename(b) for b in books] == ["Bootcamp collections call list - Anmol's team - Thu 10 Dec 2026.xlsx",
                                                    "Sales call list - Calling team - Thu 10 Dec 2026.xlsx"]
    ws = load_workbook(books[0])["Shweta Pal"]
    col_a = [ws.cell(r, 1).value for r in range(6, ws.max_row + 1)]
    assert "Collection leads (1)" in col_a and any(str(v).startswith("Chat and failed-payment leads (1)") for v in col_a)
    summary = load_workbook(books[0])["Team summary"]
    assert summary.cell(6, 4).value == 1  # Shweta's open leads in the table: the collection lead only
    assert "1 open chat and failed-payment leads" in summary.cell(2, 1).value
    plan = json.load(open(saved))["leads"]
    assert (plan["2"]["kind"], plan["3"]["side"]) == ("chatfail", extra.CALLING)


def test_the_calling_team_pdf_and_a_kind_section_render():
    from analytics.collection_daily.sales_pdf import CallingPDF, kind_section
    l = open_lead("3", caller="Ritik Pathak", side=extra.CALLING, tl="Anmol Gakhar", kind="sales", bootcamp="Sales · ID",
                  calls=[{"t": ist("2026-12-09 12:00"), "out": True, "answered": True, "dur": 300, "by": "Ritik Pathak", "team": True}])
    rows = morning.plan([l], {"3": {"status": "hot", "payment": "UPI · Thu 10 Dec", "last_talk": "Will pay tomorrow"}}, date(2026, 12, 10))
    doc = CallingPDF([l], rows, {}, ist("2026-12-10 07:00"), date(2026, 12, 10), {}, {}, extra.Counter({"Ritik Pathak": 5})).html()
    assert "Hot and warm leads" in doc and "Will pay tomorrow" in doc and "5 open leads of other courses" in doc
    sec = kind_section("sales", [l], rows, ist("2026-12-10 07:00"), date(2026, 12, 10), lambda c: "Anmol Gakhar")
    assert "Sales leads" in sec and "1 dials, 1 real talks" in sec and "Ritik Pathak" in sec


def test_without_xlsx_only_the_plan_is_written(tmp_path):
    books, saved = morning.build([open_lead("1")], {"1": {"status": "hot"}}, date(2026, 12, 10), ist("2026-12-10 07:00"), str(tmp_path),
                                 xlsx=False)
    assert books == [] and os.listdir(tmp_path) == ["plan_2026-12-10.json"] and "1" in json.load(open(saved))["leads"]


def test_the_calling_team_lists_are_grouped_by_caller():
    from analytics.collection_daily.sales_pdf import CallingPDF
    call = lambda who: [{"t": ist("2026-12-09 12:00"), "out": True, "answered": True, "dur": 300, "by": who, "team": True}]
    a = open_lead("3", caller="Ritik Pathak", side=extra.CALLING, tl="Anmol Gakhar", kind="sales", bootcamp="Sales · ID", calls=call("Ritik Pathak"))
    b = open_lead("4", caller="Nirbhay", side=extra.CALLING, tl="Anmol Gakhar", kind="sales", bootcamp="Sales · ID", calls=call("Nirbhay"))
    c = open_lead("5", caller="Ritik Pathak", side=extra.CALLING, tl="Anmol Gakhar", kind="sales", bootcamp="Sales · ID", calls=call("Ritik Pathak"))
    j = {k: {"status": "hot", "payment": "UPI · Thu 10 Dec", "last_talk": f"Talk {k}"} for k in ("3", "4", "5")}
    rows = morning.plan([a, b, c], j, date(2026, 12, 10))
    doc = CallingPDF([a, b, c], rows, {}, ist("2026-12-10 07:00"), date(2026, 12, 10), {}, {}, extra.Counter()).html()
    hot = doc[doc.index("3. Hot and warm"):]
    assert '<tr class="grp"><td colspan="7">Nirbhay (1)</td></tr>' in hot and '<td colspan="7">Ritik Pathak (2)</td>' in hot
    assert hot.index("Nirbhay (1)") < hot.index("Talk 4") < hot.index("Ritik Pathak (2)") < hot.index("Talk 3")
    pay = doc[doc.index("1 · Will pay today"):doc.index("2 · Call-backs")]
    assert "Nirbhay (1)" in pay and "Ritik Pathak (2)" in pay
