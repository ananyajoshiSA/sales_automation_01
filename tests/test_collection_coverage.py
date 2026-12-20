import json
from collections import Counter

import pytest

from analytics.collection_daily import coverage

M, P = "Mayur", "Puja / Anmol"


def test_downloaded_leads_missing_from_the_reports_stop_the_run():
    # 15-18 Dec 2026: 5 Dec and 12 Dec leads were downloaded with the callers but never read into the reports
    sheet = {(M, "2026-12-05"): 145, (P, "2026-12-05"): 163, (M, "2026-11-28"): 60}
    read = {(M, "2026-11-28"): 60}
    stops, gaps = coverage.assess(sheet, read, Counter({"2026-12-05": 320, "2026-11-28": 70}), Counter({"2026-12-05": 307, "2026-11-28": 66}))
    assert len(stops) == 1 and stops[0].startswith("2026-12-05 bootcamp: 307 tagged leads")
    assert len(gaps) == 2


def test_a_sheet_bootcamp_never_downloaded_stops_the_run():
    stops, _ = coverage.assess({(M, "2026-12-19"): 40}, {}, Counter(), Counter())
    assert stops and "did not cover" in stops[0]


def test_small_gaps_and_a_bootcamp_still_with_the_ad_are_listed_not_stopped():
    sheet = {(P, "2026-10-31"): 64, (M, "2026-12-12"): 72, (M, "2026-12-19"): 50, (P, "2026-11-21"): 100}
    read = {(P, "2026-10-31"): 54, (M, "2026-12-12"): 72, (P, "2026-11-21"): 97, (M, "2026-12-19"): 3}
    tagged = Counter({"2026-10-31": 60, "2026-12-12": 80, "2026-12-19": 50, "2026-11-21": 100})
    with_callers = Counter({"2026-10-31": 54, "2026-12-12": 72, "2026-12-19": 3, "2026-11-21": 97})
    stops, gaps = coverage.assess(sheet, read, tagged, with_callers)
    assert stops == []
    assert gaps == ["Mayur, 2026-12-19 bootcamp: 3 of the pool sheet's 50 leads are in the reports "
                    "(not given to the team's callers in LeadSquared yet?).",
                    "Puja / Anmol, 2026-10-31 bootcamp: 54 of the pool sheet's 64 leads are in the reports."]


def test_downloaded_counts_come_from_the_files(tmp_path):
    w = tmp_path / "w6"
    w.mkdir()
    (w / "meta.json").write_text(json.dumps({"bootcamps": [], "team_callers": ["Asha"]}))
    (w / "tagged_leads.json").write_text(json.dumps([
        {"mx_Bootcamp_collections": "Women AI Bootcamp Collections - 5th December'26", "OwnerIdName": "Asha"},
        {"mx_Bootcamp_collections": "Women AI Bootcamp Collections - 5th December'26", "OwnerIdName": "AD"},
        {"mx_Bootcamp_collections": "Strategic HR Bootcamp Collection - 12th December'26", "OwnerIdName": "Asha "}]))
    tagged, with_callers, tag_days = coverage.downloaded(str(tmp_path))
    assert tagged == {"2026-12-05": 2, "2026-12-12": 1} and with_callers == {"2026-12-05": 1, "2026-12-12": 1}
    assert tag_days is None  # an older folder does not say which tags LeadSquared has
    (w / "meta.json").write_text(json.dumps({"team_callers": ["Asha"], "tag_days": ["2026-12-05", "2026-12-12"]}))
    assert coverage.downloaded(str(tmp_path))[2] == {"2026-12-05", "2026-12-12"}


def test_a_bootcamp_leadsquared_has_not_tagged_yet_is_listed_not_stopped():
    # 21 Dec 2026: the 19-21 Dec bootcamp was in the pool sheet before LeadSquared had its collections tag
    tag_days = {"2026-12-05", "2026-12-12"}
    stops, gaps = coverage.assess({(M, "2026-12-19"): 49}, {}, Counter(), Counter(), tag_days)
    assert stops == [] and "no Bootcamp collections tag" in gaps[0]
    stops, _ = coverage.assess({(M, "2026-12-12"): 49}, {}, Counter(), Counter(), tag_days)
    assert stops and "did not cover" in stops[0]  # tagged in LeadSquared but not downloaded: still a stop
