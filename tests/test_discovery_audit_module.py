from __future__ import annotations

import json

from analytics.discovery_audit_module import find, reading, report, transcripts

DAY = "2026-11-13"


def stage(created_utc: str, current: str, by: str = "System") -> dict:
    return {"CreatedOn": created_utc, "Data": [{"Key": "PreviousStage", "Value": "Call Not Picking Up"},
                                               {"Key": "CurrentStage", "Value": current}, {"Key": "CreatedBy", "Value": by}]}


def call(lead: str, start_utc: str, status: str = "Answered", secs: int = 600, caller: str | None = "Caller One", **kw) -> dict:
    return {"activity_id": f"a-{start_utc}", "lead_id": lead, "start_utc": start_utc, "status": status, "duration": secs,
            "caller": caller, "direction": "outbound", "lead_number": "+91-9876543210", **kw}


LEAD = {"ProspectID": "lead-0001-aaaa", "FirstName": "Test", "Phone": "+91-9876543210", "ProspectStage": "Discovery Call Done"}


def test_changed_on_uses_the_ist_day_of_the_move_into_the_stage():
    hist = [stage("2026-11-12 18:40:00", "Discovery Call Done"),   # 13 Nov 00:10 IST
            stage("2026-11-04 04:42:00", "Call Not Picking Up")]
    assert find.changed_on(hist, DAY).strftime("%H:%M") == "18:40"
    assert find.changed_on(hist, "2026-11-12") is None
    assert find.changed_on([stage("2026-11-13 09:00:00", "Roadmap Done")], DAY) is None


def test_pick_takes_the_calls_of_the_day_up_to_the_change_only():
    hist = [stage("2026-11-13 09:43:00", "Discovery Call Done")]          # 15:13 IST
    calls = [call(LEAD["ProspectID"], "2026-11-13 05:30:00", secs=300),     # 11:00 IST, dropped
             call(LEAD["ProspectID"], "2026-11-13 09:35:00", secs=600),     # 15:05 IST, still going at the change
             call(LEAD["ProspectID"], "2026-11-13 12:48:19", secs=789),     # 18:18 IST, follow-up after the change
             call(LEAD["ProspectID"], "2026-11-12 10:00:00"),               # previous day: not used
             call("someone-else", "2026-11-13 09:00:00")]
    e = find.pick(LEAD, hist, calls, DAY)
    assert [c["duration"] for c in e["calls"]] == [300, 600]
    assert e["calls_day"] == DAY and not e.get("moved_without_call")
    assert find.pick(LEAD, [], calls, DAY) is None


def test_a_lead_moved_without_a_call_that_day_is_flagged_not_scored(tmp_path):
    hist = [stage("2026-11-13 04:00:00", "Discovery Call Done")]                  # 09:30 IST
    calls = [call(LEAD["ProspectID"], "2026-11-12 11:00:00", secs=700),            # day before
             call(LEAD["ProspectID"], "2026-11-13 03:00:00", secs=4),              # 08:30 IST, too short
             call(LEAD["ProspectID"], "2026-11-13 10:00:00", secs=500, caller="Caller Two")]  # after the move
    e = find.pick(LEAD, hist, calls, DAY)
    assert e["calls_day"] == DAY and e["moved_without_call"] and len(e["calls"]) == 1
    assert e["last_call_before"]["duration"] == 700 and e["first_call_after"]["duration"] == 500
    assert report.status(e, str(tmp_path))[0] == "MOVED_WITHOUT_CALL"
    assert "a day after" in report.moved_without_call(e)[0]
    e2 = find.pick(LEAD, hist, calls[1:], DAY)
    assert "before the call" in report.moved_without_call(e2)[0] and report.callers(e2) == "Caller Two"


def test_flatten_lead_call_reads_the_fields_under_activity_fields():
    a = {"Id": "x1", "CreatedOn": "2026-11-13 09:28:26", "RelatedProspectId": "L",
         "ActivityFields": {"ActivityEvent_Note": "Caller{=}Rounak{next}Duration{=}891{next}Status{=}Answered{next}"
                                                  'SourceData{=}{"DestinationNumber":"+91-9000000000"}{next}',
                            "CreatedOn": "11/13/2026 9:28:26 AM"}}
    c = find.flatten_lead_call(a, 22)
    assert (c["caller"], c["duration"], c["status"], c["start_utc"]) == ("Rounak", 891, "Answered", "2026-11-13 09:28:26")
    assert c["lead_number"] == "+91-9000000000" and c["activity_id"] == "x1"


def subs(**kw) -> dict:
    s = {"interest": 2, "burning_problem": 1, "buying_signals": 1, "objections": 1.5, "commitment": 1,
         "objection_raised": False, "open_concern": True}
    return {**s, **kw}


def test_scores_relaxed_strict_and_pdf_band():
    rel, strict = reading.totals(subs())
    assert (rel, strict) == (6.5, 5.75)
    assert reading.relaxed_label(rel) == "H" and reading.strict_label(strict) == "M" and reading.pdf_band(strict) == "WARM"
    assert reading.totals(subs(objection_raised=True, objections=0.75)) == (5.75, 5.75)
    assert reading.relaxed_label(3.9) == "L" and reading.strict_label(6.9) == "M" and reading.pdf_band(7.0) == "HOT"


TRANSCRIPT = "Hello this is Ravi. You can easily earn from like six dollars to 25 dollars an hour. I'm facing a financial issue."


def good_result() -> dict:
    sheet = {c: "Not discussed" for c in reading.READER_COLUMNS}
    sheet.update({"Caller Name": "Ravi", "Primary Pain Identified": "Jobless and facing a financial issue",
                  "IIT Compliance": "Not Mentioned", "Pitch Discipline": 'CRITICAL: Income projection ("you can easily earn from like six dollars to 25 dollars an hour")',
                  "Red Flags — Missed Discovery Signals": 'Lead said "i\'m facing a financial issue" | b'})
    return {"lead_key": "k", "subscores": subs(), "subscore_reasons": {k: "r" for k in reading.SUBSCORES},
            "burning_problem": "IDENTIFIED",
            "compliance_flags": 'CRITICAL: Income projection ("you can easily earn from like six dollars to 25 dollars an hour")',
            "sheet": sheet, "pdf": {**{f: "x" for f in reading.PDF_FIELDS}, "what_went_wrong": ["a"], "improvements": ["b"]},
            "tags": {"strengths": ["dated_next_step"], "gaps": ["income_claim"]}, "quality_note": ""}


def test_a_complete_result_passes_and_is_marked_ok(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps(good_result()))
    assert reading.check(str(p), TRANSCRIPT) == []
    assert reading.finished(str(p), TRANSCRIPT)
    assert not reading.finished(str(p), TRANSCRIPT + " a later call")   # different calls: read again
    p.write_text(json.dumps({**good_result(), "quality_note": "edited"}))
    assert not reading.finished(str(p), TRANSCRIPT)


def test_checker_rejects_invented_quotes_inconsistency_and_bad_values():
    r = good_result()
    r["sheet"]["Closer Briefing"] = 'Lead said "I will pay tomorrow"'
    r["burning_problem"] = "NOT IDENTIFIED"
    r["sheet"]["IIT Compliance"] = "Maybe"
    r["subscores"]["commitment"] = 2
    r["sheet"]["Coaching Action (Caller-Specific)"] = "a | b | c | d"
    out = " ".join(reading.problems(r, TRANSCRIPT))
    for bit in ("I will pay tomorrow", "Not identified", "IIT Compliance", "commitment", "at most 3"):
        assert bit in out


def test_flag_quote_must_be_in_double_quotes():
    r = {**good_result(), "compliance_flags": "CRITICAL: Income projection (you can easily earn from like six dollars to 25 dollars an hour)"}
    assert any("compliance_flags" in p for p in reading.problems(r, TRANSCRIPT))


def test_flag_must_also_appear_in_pitch_discipline():
    r = good_result()
    r["sheet"]["Pitch Discipline"] = "No prohibited claim evident."
    assert any("Pitch Discipline" in p for p in reading.problems(r, TRANSCRIPT))


def test_callers_come_from_the_call_records_never_the_stage_change():
    e = {"lead": LEAD, "calls": [call("L", "2026-11-13 08:00:00", caller="Caller Two"), call("L", "2026-11-13 09:00:00", status="NotAnswered", caller="Other")]}
    assert report.callers(e) == "Caller Two"
    e = {"lead": LEAD, "calls": [call("L", "2026-11-13 08:00:00", caller=None, user_id="u-1")]}
    assert report.callers(e) == "Unverified (user id u-1)"


def test_status_and_mobile(tmp_path):
    e = {"lead": LEAD, "calls_day": DAY, "calls": [call(LEAD["ProspectID"], "2026-11-13 08:00:00", secs=12)]}
    assert report.status(e, str(tmp_path))[0] == "MOVED_WITHOUT_CALL"
    e["calls"] = [call(LEAD["ProspectID"], "2026-11-13 08:00:00", transcript=None)]
    assert report.status(e, str(tmp_path))[0] == "TRANSCRIPT_NOT_FOUND"
    e["calls"][0]["transcript"] = "text"
    assert report.status(e, str(tmp_path))[0] == "PENDING_ANALYSIS"
    assert report.mobile(e) == "9876543210"


def test_transcript_numbers_include_each_calls_number_and_the_leads_phones():
    e = {"lead": {**LEAD, "Mobile": "+91-9111111111"},
         "calls": [call("L", "2026-11-13 08:00:00", lead_number="+91-9222222222"), call("L", "2026-11-13 09:00:00", lead_number=None)]}
    n = transcripts.normalize_phone
    assert transcripts.numbers_of(e) == [n("+91-9222222222"), n("+91-9876543210"), n("+91-9111111111")]
    lc = transcripts.ls_calls(e)
    assert lc[1]["lead_number"] == n("+91-9222222222") and lc[0]["t"].year == 2026


def test_review_splits_into_parts_numbers_on_and_applies_each_verdict_once(tmp_path):
    from analytics.discovery_audit_module import review
    folder = tmp_path / "reading"
    (folder / "results").mkdir(parents=True)
    entries = []
    for i in range(review.PER_PART + 1):
        e = {"lead": {**LEAD, "ProspectID": f"lead{i:04d}-x"}, "calls_day": DAY,
             "calls": [call("L", "2026-11-13 08:00:00", transcript=TRANSCRIPT)]}
        entries.append(e)
        p = folder / "results" / f"{reading.lead_key(e)}.json"
        p.write_text(json.dumps({**good_result(), "lead_key": reading.lead_key(e)}))
        assert reading.check(str(p), reading.day_text(e)) == []
    parts = review.prepare(entries, str(folder))
    assert [p.rsplit("/", 1)[1] for p in parts] == ["in_01.json", "in_02.json"]
    keys = [x["lead_key"] for p in parts for x in json.load(open(p))]
    out = [{"lead_key": k, "verdict": "keep", "compliance_flags": "", "pitch_discipline": "", "reason": "ok"} for k in keys]
    out[0] = {"lead_key": keys[0], "verdict": "change", "compliance_flags": "none",
              "pitch_discipline": "No prohibited claim evident.", "reason": "figure was the lead's"}
    (folder / "review" / "out_01.json").write_text(json.dumps(out[:review.PER_PART]))
    (folder / "review" / "out_02.json").write_text(json.dumps(out[review.PER_PART:]))
    done = review.apply(entries, str(folder))
    assert (done["kept"], done["changed"]) == (review.PER_PART, 1), done["failed"]
    r = json.load(open(folder / "results" / f"{keys[0]}.json"))
    assert r["compliance_flags"] == "NONE" and r["review"]["before"].startswith("CRITICAL")
    assert review.apply(entries, str(folder)) == {"kept": 0, "changed": 0, "failed": []}
    assert review.prepare(entries, str(folder)) == []
    # The lead is read again on different calls: the earlier verdict must not land on the new reading.
    entries[0]["calls"][0]["transcript"] = TRANSCRIPT + " Talk tomorrow."
    p0 = folder / "results" / f"{keys[0]}.json"
    p0.write_text(json.dumps({**good_result(), "lead_key": keys[0]}))
    assert reading.check(str(p0), reading.day_text(entries[0])) == []
    assert review.apply(entries, str(folder)) == {"kept": 0, "changed": 0, "failed": []}
    assert [x.rsplit("/", 1)[1] for x in review.prepare(entries, str(folder))] == ["in_03.json"]


def test_missing_transcripts_are_retried_twice_then_marked_final(tmp_path, monkeypatch):
    from analytics.discovery_audit_module import __main__ as cli
    monkeypatch.setattr(cli, "BASE", str(tmp_path))
    e = {"lead": LEAD, "calls_day": "2026-11-11", "calls": [call(LEAD["ProspectID"], "2026-11-11 08:00:00", transcript=None)]}

    def run(day: str, carried: list[dict]) -> list[dict]:
        (tmp_path / day).mkdir()
        (tmp_path / day / "leads.json").write_text(json.dumps(carried))
        return carried

    run("2026-11-11", [e])
    second = cli.retry_earlier("2026-11-12")
    assert [x["tries"] for x in second] == [2] and "try 2 of 3" in report.status(second[0], str(tmp_path))[1]
    run("2026-11-12", second)
    third = cli.retry_earlier("2026-11-13")
    assert [x["tries"] for x in third] == [3] and "not retried again" in report.status(third[0], str(tmp_path))[1]
    run("2026-11-13", third)
    assert cli.retry_earlier("2026-11-14") == []


def test_a_lead_audited_in_a_later_run_is_not_carried_again(tmp_path, monkeypatch):
    from analytics.discovery_audit_module import __main__ as cli
    monkeypatch.setattr(cli, "BASE", str(tmp_path))
    late = {"lead": LEAD, "calls_day": "2026-11-11", "calls": [call(LEAD["ProspectID"], "2026-11-11 08:00:00", transcript=None)]}
    other = {**late, "lead": {**LEAD, "ProspectID": "lead-9999-bbbb"}}
    for day, entries in (("2026-11-11", [late, other]),
                         ("2026-11-12", [{**late, "tries": 2, "calls": [call(LEAD["ProspectID"], "2026-11-11 08:00:00",
                                                                             transcript=TRANSCRIPT)]}])):
        (tmp_path / day).mkdir()
        (tmp_path / day / "leads.json").write_text(json.dumps(entries))
    key = reading.lead_key(late)
    (tmp_path / "2026-11-12" / "reading" / "results").mkdir(parents=True)
    p = tmp_path / "2026-11-12" / "reading" / "results" / f"{key}.json"
    p.write_text(json.dumps({**good_result(), "lead_key": key}))
    carried = json.load(open(tmp_path / "2026-11-12" / "leads.json"))[0]
    assert reading.check(str(p), reading.day_text(carried)) == []   # audited in the 12 Nov run
    # the 11 Nov run still lists it as late; only the lead no later run picked up comes back
    assert [x["lead"]["ProspectID"] for x in cli.retry_earlier("2026-11-13")] == ["lead-9999-bbbb"]


def test_every_tab_with_a_lead_shows_its_number_so_a_search_finds_it(tmp_path, monkeypatch):
    import openpyxl
    monkeypatch.setattr(report, "print_pdf", lambda doc, html, pdf: open(pdf, "wb").write(b"%PDF-1.4"))
    moved = find.pick(LEAD, [stage("2026-11-13 04:00:00", "Discovery Call Done")],
                      [call(LEAD["ProspectID"], "2026-11-13 10:00:00")], DAY)
    late = {"lead": {**LEAD, "ProspectID": "lead-9999-bbbb", "Phone": None, "Mobile": "9123456780"},
            "stage_changed_utc": "2026-11-13 09:00:00", "calls_day": DAY,
            "calls": [call("lead-9999-bbbb", "2026-11-13 08:00:00", transcript=None)]}
    out = report.build(DAY, [moved, late], str(tmp_path / "f"), str(tmp_path / "out"), str(tmp_path / "history.jsonl"))
    wb = openpyxl.load_workbook(out["xlsx"])
    for tab, number in (("Moved without a call", "9876543210"), ("Needs a Check", "9123456780"), ("Calls", "9123456780")):
        ws = wb[tab]
        col = [c.value for c in ws[1]].index("Mobile Number")
        assert number in [r[col] for r in ws.iter_rows(min_row=2, values_only=True)], tab


def test_under_review_leads_are_marked_everywhere_and_the_email_gets_a_note(tmp_path, monkeypatch):
    import openpyxl
    from analytics.discovery_audit_module import hold
    pages = {}
    monkeypatch.setattr(report, "print_pdf", lambda doc, html, pdf: (pages.__setitem__(pdf, doc), open(pdf, "wb").write(b"%PDF-1.4")))
    hist = lambda utc: [stage(utc, "Discovery Call Done")]
    batch = [find.pick({**LEAD, "ProspectID": f"lead-00{i}0-batch"}, hist(f"2026-11-13 07:3{i}:00"), [], DAY) for i in range(3)]
    alone = find.pick({**LEAD, "ProspectID": "lead-0099-alone"}, hist("2026-11-13 04:00:00"), [], DAY)
    held = {reading.lead_key(x): "moved in one batch by Caller X, 13:00-13:05" for x in batch}
    late = hold.late_note(DAY, "2026-11-15")
    out = report.build(DAY, batch + [alone], str(tmp_path / "f"), str(tmp_path / "out"), str(tmp_path / "h.jsonl"), held, late)
    assert out["under_review"] == 3 and out["late"]
    assert out["attention"] == ("LATE: this is the audit of 13 Nov, sent on 15 Nov because an earlier daily run did not finish.\n"
                                "UNDER REVIEW: 3 leads (moved in one batch by Caller X, 13:00-13:05). Don't act on these rows yet; "
                                "a corrected copy will follow if the decision changes them. Everything else is final.")
    ws = openpyxl.load_workbook(out["xlsx"])["Moved without a call"]
    head = [c.value for c in ws[1]]
    rows = [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True)]
    review = [r for r in rows if r["Review status"].startswith("UNDER REVIEW")]
    assert len(review) == 3 and all(r["What to do"] == hold.DONT_ACT for r in review)
    final = [r for r in rows if r["Review status"] == "Final"]
    assert len(final) == 1 and final[0]["What to do"] != hold.DONT_ACT
    assert ws.cell(2 + rows.index(review[0]), 1).fill.fgColor.rgb.endswith("FFF4D6")
    summary = openpyxl.load_workbook(out["xlsx"])["Summary"]
    assert summary.cell(3, 1).value.startswith("LATE:") and summary.cell(4, 1).value.startswith("UNDER REVIEW: 3 leads")
    doc = pages[out["summary_pdf"]]
    assert "class=rev" in doc and "Under review: 3 leads" in doc and "UNDER REVIEW (don&#39;t act yet)" in doc
    assert "1 lead was moved without a call first" in doc and "3 more moved without a call are under review" in doc
    plain = report.build(DAY, [alone], str(tmp_path / "g"), str(tmp_path / "out2"), str(tmp_path / "h2.jsonl"))
    assert plain["attention"] == "" and plain["under_review"] == 0
    assert "class=rev" not in pages[plain["summary_pdf"]]


def test_hold_by_window_or_key_then_clear_and_the_note_is_rewritten_every_build(tmp_path, monkeypatch, capsys):
    import pytest
    from analytics.discovery_audit_module import __main__ as cli, hold
    monkeypatch.setattr(cli, "BASE", str(tmp_path))
    hist = lambda utc: [stage(utc, "Discovery Call Done")]
    batch = [find.pick({**LEAD, "ProspectID": f"lead-00{i}0-batch"}, hist(f"2026-11-13 07:3{i}:00"), [], DAY) for i in range(3)]
    other = find.pick({**LEAD, "ProspectID": "lead-0099-other"}, hist("2026-11-13 09:00:00"), [], DAY)
    (tmp_path / DAY).mkdir()
    (tmp_path / DAY / "leads.json").write_text(json.dumps(batch + [other]))
    f = str(tmp_path / DAY)
    cli.main(["hold", DAY, "--reason", "batch move by X", "--moved-between", "13:00-13:01"])  # 07:30 and 07:31 UTC
    assert sorted(hold.load(f)) == sorted(reading.lead_key(x) for x in batch[:2])
    cli.main(["hold", DAY, reading.lead_key(other), "--reason", "  odd   stage   history "])
    assert hold.load(f)[reading.lead_key(other)] == "odd stage history"
    for bad in (["--reason", "x"], ["nope_key", "--reason", "x"], [reading.lead_key(other)], ["--reason", "x", "--moved-between", "1pm"]):
        with pytest.raises(SystemExit):
            cli.main(["hold", DAY, *bad])
    cli.main(["hold", DAY, reading.lead_key(other), "--clear"])
    assert len(hold.load(f)) == 2
    cli.main(["hold", DAY, "--clear"])
    assert hold.load(f) == {} and not (tmp_path / DAY / hold.FILE).exists()
    assert hold.write_note(f, "") and (tmp_path / DAY / hold.NOTE).read_text() == ""
    assert hold.late_note(DAY, "2026-11-14") == "" and "LATE" in hold.late_note(DAY, "2026-11-16")
    assert len(hold.attention("", [("r" * 200, 5)] * 4)) <= 600


def test_a_days_calls_are_read_together_short_untranscribed_ones_left_out(tmp_path):
    lid = LEAD["ProspectID"]
    e = {"lead": LEAD, "calls_day": DAY, "call_rule": find.CALL_RULE, "calls": [
        call(lid, "2026-11-13 05:00:00", status="NotAnswered", secs=0),
        call(lid, "2026-11-13 05:10:00", secs=45, transcript=None),             # short, no transcript: left out
        call(lid, "2026-11-13 06:00:00", secs=600, transcript="first part of the discovery"),
        call(lid, "2026-11-13 07:00:00", secs=300, transcript="second part, same counsellor")]}
    text = reading.day_text(e)
    assert "first part" in text and "second part" in text and "45 s" not in text and "not answered" in text
    assert report.status(e, str(tmp_path))[0] == "PENDING_ANALYSIS"


def test_a_long_call_with_no_transcript_is_waited_for_then_read_with_what_there_is(tmp_path):
    lid = LEAD["ProspectID"]
    e = {"lead": LEAD, "calls_day": DAY, "call_rule": find.CALL_RULE, "calls": [
        call(lid, "2026-11-13 02:41:00", secs=146, transcript="voicemail greeting"),
        call(lid, "2026-11-13 03:03:00", secs=913, transcript=None)]}
    st, why = report.status(e, str(tmp_path))
    assert st == "TRANSCRIPT_NOT_FOUND" and "08:33 (15 min)" in why and "try 1 of 3" in why
    e["tries"] = report.MAX_TRIES
    assert report.status(e, str(tmp_path))[0] == "PENDING_ANALYSIS"
    assert "(no transcript found)" in reading.day_text(e)


def test_runs_read_before_the_rule_keep_their_text(tmp_path):
    lid = LEAD["ProspectID"]
    e = {"lead": LEAD, "calls_day": DAY, "calls": [call(lid, "2026-11-13 05:10:00", secs=45, transcript=None),
                                                   call(lid, "2026-11-13 06:00:00", secs=913, transcript=None),
                                                   call(lid, "2026-11-13 07:00:00", secs=300, transcript="talk")]}
    assert reading.day_text(e).count("(no transcript found)") == 2
    assert report.status(e, str(tmp_path))[0] == "PENDING_ANALYSIS"


def test_only_the_discovery_counsellors_calls_are_read_and_merged():
    lid = LEAD["ProspectID"]
    e = {"lead": LEAD, "calls_day": DAY, "note": "", "calls": [
        call(lid, "2026-11-13 04:00:00", secs=200, caller="Other One", transcript="a quick hello"),
        call(lid, "2026-11-13 05:00:00", secs=600, caller="Caller One", transcript="first part of the discovery"),
        call(lid, "2026-11-13 06:00:00", status="NotAnswered", secs=0, caller="Caller One"),
        call(lid, "2026-11-13 07:00:00", secs=300, caller="Caller One", transcript="second part"),
        call(lid, "2026-11-13 07:30:00", secs=40, caller=None, transcript="no caller on record")]}
    assert find.discovery_counsellor(e["calls"]) == "Caller One"
    find.keep_discovery_counsellor(e)
    text = reading.day_text(e)
    assert "first part" in text and "second part" in text and "no caller on record" in text and "quick hello" not in text
    assert [c["caller"] for c in e["other_counsellor_calls"]] == ["Other One"]
    assert "Only Caller One's calls are read" in e["note"] and "1 call(s) by Other One" in e["note"]
    assert report.callers(e) == "Caller One"
    find.keep_discovery_counsellor(e)  # a carried-over lead is filtered again without a second note
    assert e["note"].count("Only Caller One") == 1


def test_discovery_counsellor_tie_goes_to_the_later_call_and_no_call_leads_are_untouched():
    lid = LEAD["ProspectID"]
    calls = [call(lid, "2026-11-13 05:00:00", secs=300, caller="Early"), call(lid, "2026-11-13 06:00:00", secs=300, caller="Late")]
    assert find.discovery_counsellor(calls) == "Late"
    e = {"lead": LEAD, "calls_day": DAY, "moved_without_call": True, "calls": list(calls)}
    assert find.keep_discovery_counsellor(e)["calls"] == calls
