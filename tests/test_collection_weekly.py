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
