from collections import Counter
from datetime import date, datetime, timedelta

from analytics.collection_daily import weekly
from integrations.timeutil import IST

DAY = date(2026, 12, 15)


def at(h: int, m: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, h, m, tzinfo=IST)


def lead(lid: str, name: str, calls=(), enrolled_at=None) -> dict:
    return {"lead_id": lid, "name": name, "calls": [{"t": t, "out": True, "answered": dur > 0, "dur": dur, "by": "A"} for t, dur in calls],
            "enrolled_at": enrolled_at}


def test_week_is_seven_days_ending_on_the_last_day():
    assert weekly.days_of(date(2026, 12, 17)) == [date(2026, 12, 11) + timedelta(days=k) for k in range(7)]


def test_list_follow_through_counts_priority_groups_only_and_skips_leads_gone():
    by_id = {"1": lead("1", "Ravi Kumar", [(at(11), 300)]), "2": lead("2", "Sita Rao", [(at(12), 0)]), "3": lead("3", "Om Das")}
    plan = {"1": {"caller": "A", "group": 1}, "2": {"caller": "A", "group": 3}, "3": {"caller": "A", "group": 4},
            "4": {"caller": "A", "group": 2}, "5": {"caller": "A", "group": 6}}
    per_caller, per_group, gone = weekly.list_follow_through({DAY: plan}, by_id)
    assert per_caller["A"] == Counter(listed=3, dialled=2, reached=1)
    assert per_group[(DAY, 4)] == Counter(listed=1)
    assert gone == 1  # lead 4 is no longer the team's; lead 5 (group 6) is not a priority group


def test_named_leads_match_one_lead_on_the_callers_list():
    by_id = {"1": lead("1", "Abhijit Barahate", [(at(11), 0)]), "2": lead("2", "Ravi Kumar"), "3": lead("3", "Ravi Shankar")}
    plan = {k: {"caller": "A", "group": 5} for k in by_id}
    cards = {DAY: {"A": {"today": ["Abhijit 11:00: confirm card payment", "Ravi: call back", "Ravi Shankar – send link",
                                   "Call every 48-hour lead twice"]}}}
    assert weekly.named_follow_through(cards, {DAY: plan}, by_id)["A"] == Counter(named=2, dialled=1)


def test_lagging_needs_two_of_three_measures_below_seventy_percent():
    day = {"A": Counter(dials=100, real=10, talk_secs=3000), "B": Counter(dials=90, real=9, talk_secs=2800),
           "C": Counter(dials=60, real=9, talk_secs=1000), "D": Counter(dials=95, real=5, talk_secs=2900),
           "E": Counter(dials=0)}
    assert dict(weekly.lagging_days({DAY: day}, [DAY], {})) == {"C": [DAY]}


def test_payment_mode_from_status_and_financier():
    assert weekly.mode_of("One shot", "LawSikho") == "One shot"
    assert weekly.mode_of("Disbursed", "Amount recovered in Lawsikho one shot") == "One shot"  # community sheet wording
    assert weekly.mode_of("Installments", "PayU") == "Instalments"
    assert weekly.mode_of("Disbursed", "2nd installment") == "Instalments"
    assert weekly.mode_of("Disbursed", "Amount received from Shopse") == "EMI"
    assert weekly.mode_of("disbursed", "PayU") == "EMI"
    assert weekly.mode_of("Disbursed", "Fibe") == "Loan"
    assert weekly.mode_of("Disbursed", "LawSikho") == "Paid, mode not stated"
    assert weekly.mode_of("Booking fees received", "LawSikho") is None and weekly.mode_of("Drop", "") is None


def test_sheet_week_counts_money_and_new_recoveries_per_owner():
    row = lambda phone, st, got, mode="LawSikho", owner="A": {"phone": phone, "bootcamp_raw": "B", "status": st, "received": got,
                                                             "payment_mode": mode, "owner": owner}
    start = [row("1", "Booking fees received", 5000), row("2", "Booking fees received", 5000), row("3", "Disbursed", 50000, "Fibe")]
    now = [row("1", "Disbursed", 50000, "PayU"), row("2", "Drop", 5000), row("3", "Disbursed", 50000, "Fibe"),
           row("4", "One shot", 60000)]  # lead 4 is new since the start: its money was the sale's
    assert weekly.sheet_week(now, start)["A"] == Counter(cash=45000, recovered=1, EMI=1, dropped=1)


def full_lead(calls=(), follow_ups=(), caller="A") -> dict:
    return {"lead_id": "1", "name": "Ravi Kumar", "caller": caller, "tl": "T", "follow_ups": list(follow_ups),
            "calls": [{"t": t, "out": out, "answered": False, "dur": 0, "by": caller} for t, out in calls]}


def test_missed_follow_ups_list_the_next_dial_and_skip_kept_or_open_ones():
    fus = [{"due": at(11), "kept": False, "source": "lsq"}, {"due": at(15), "kept": True, "source": "lsq"},
           {"due": at(19), "kept": None, "source": "agreed"}]
    l = full_lead([(at(16), True)], fus)
    got = weekly.missed_follow_ups([l], DAY, DAY, {}, at(20))
    assert [(x["due"], x["next"]) for x in got] == [(at(11), at(16))]
    assert weekly.missed_follow_ups([l], DAY, DAY, {"A": [(DAY, DAY)]}, at(20)) == []  # on leave that day


def test_unreturned_calls_group_a_leads_calls_by_day():
    nxt = DAY + timedelta(days=1)
    l = full_lead([(at(10), False), (at(10, 30), True), (at(17), False), (at(18), False), (at(9, 15, nxt), True)])
    got = weekly.unreturned_calls([l], DAY, DAY, {}, at(12, 0, nxt))
    assert [(x["day"], x["times"], x["back"]) for x in got] == [(DAY, [at(17), at(18)], at(9, 15, nxt))]
    assert weekly.late(at(17), at(9, 15, nxt), at(12, 0, nxt)).endswith("(next day)")


def test_report_card_grade_and_focus():
    assert weekly.grade({"days": "Good", "list": "Good"}) == "A"
    assert weekly.grade({"days": "Good", "list": "OK"}) == "B"
    assert weekly.grade({"days": "Poor", "list": "OK"}) == "C"
    assert weekly.grade({"days": "Poor", "fu": "Poor"}) == "D"
    assert weekly.focus({"effort": "OK", "fu": "Poor", "days": "Good"}) == weekly.FOCUS["fu"]
    assert weekly.focus({"effort": "Good"}) == "Keep it up"
    assert weekly.mark(0.69, 1.0, 0.7) == "Poor" and weekly.mark(85, 80, 70) == "Good"
