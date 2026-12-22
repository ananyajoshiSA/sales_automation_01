# Daily bootcamp collection reports — runbook

Agreed with the user on 17 Nov 2026. Scope: November bootcamp collection leads of both collection teams (Mayur's Elite
Changemakers: AD Sahil → TLs Sonal and Ayush, AD Raunak → TLs Anjali and Prawal; Anmol's Puja Malik: TLs Nancy,
Aditya, Shivam). Community leads come later. The Wednesday check and Friday review keep their current format until
they are redesigned.

**Lever:** speed to lead and returning leads' calls. **Measure:** one substantial conversation (answered, 2 min+) within
48 hours of allocation, target 90%+; pick-up within 48 hours is tracked next to it. Allocation is when the lead reaches
the caller's bucket (the last LeadSquared owner change to that caller); a lead allocated on Monday must have its talk
by 20:00 IST on Wednesday. Baseline from 13 Nov: talk within 48 h 78–83%, pick-up 89–94%.

**Before giving any information about a lead** (a list of leads, a flag, a status), read its LeadSquared Notes,
comments and tasks and its Salesa transcripts first, fresh at the time of the question (the user, 27 Nov 2026).

## Two reports a day (Monday to Sunday)

| Report | When | For | What |
|---|---|---|---|
| Morning call list | before calling starts | each caller, TLs | one sheet per caller: every open lead in the order below, with what was discussed, payment mode and timeline, objection, the 48-hour deadline, in one Lead details cell, and an IIT Pitch column (pitched or not, and what was said); nothing to fill in (LeadSquared records every attempt) |
| End-of-day update | end of the calling day (20:00 IST) | TLs, ADs | at the top: what was missed (follow-ups not kept, 48-hour deadlines passed, leads' calls not returned) and each caller's score; then what was achieved and the next steps. No separate "yesterday" review in the morning list |

Order of the morning list (each lead once, in its first group): 1 follow-ups due today and carried over (a saved
follow-up not kept, the lead's own call not returned); 2 the 48-hour clock (no real talk yet, overdue first); 3 Hot;
4 To be counselled; 5 Call-back requested; 6 Connected – payment not discussed; 7 Cold (WhatsApp first); last, leads
that asked to wait until a date. No per-lead scripts or guidance (the user's call).

Statuses (`docs/collection_daily_brief.md`): Hot = payment mode and timeline discussed, including loan documents
shared or promised; To be counselled = an objection raised, counselled by the same caller (leads are not moved).

Follow-ups come from the call-back time saved in LeadSquared after an answered call (the disposition form, with its
comment) and from times agreed on calls or in Notes. How each is judged (`facts.follow_ups`, `agreed_follow_ups`,
`follow_ups_counted`; changed 18 Dec 2026 after a lead was wrongly shown as missed):

- A call-back saved in LeadSquared is kept by a dial from 15 minutes before to 2 hours after its time. A time after
  20:00 IST is kept by a call the next day.
- A time agreed on a call or in a Note is kept by any call that day after the talk (11:00 is only a placeholder when
  just the day was agreed, so it is never judged by the hour).
- Not held against the caller: a follow-up due on or after the day the lead paid or was dropped; one replaced before
  its time by a newer call-back or a real talk; one with a Note on the lead written that day.
- Weekly review only: a follow-up or a lead's call on a day the team did not work is kept by a call on its next
  working day. The list of misses shows the comment written when the time was set.

## Steps (read-only; no LeadSquared writes)

```bash
D=data/coll_daily/$(date +%F)
```

1. Fetch each November bootcamp weekend into its own folder (`w1`, `w2`, ...) and the Notes:

```bash
PYTHONPATH=. .venv/bin/python scripts/fetch_bootcamp_collections.py 2026-11 2026-11 $D/w3 2026-11-14
```

```bash
PYTHONPATH=. .venv/bin/python scripts/fetch_lead_histories.py $D/w3/ids.json $D/w3/hist.jsonl
```

```bash
PYTHONPATH=. .venv/bin/python scripts/fetch_lead_notes.py 2026-10-21 $D/notes.jsonl
```

2. Comment fields, one run of transcripts and the timelines. Salesa writes a transcript some hours after the call, so
   every number with a real talk that no saved transcript covers is read again (unless already read after the data);
   run `prepare` again a minute later while it reports numbers still to fetch (`--since` limits timelines to leads with new activity,
   including new comments and Notes, after the last grading):

```bash
.venv/bin/python -m analytics.collection_daily prepare $D
```

3. Grade every lead in `$D/tl/index.json` with readers given `docs/collection_daily_brief.md`, each writing
   `$D/grade/out<n>.json`, then fold them into `$D/judgements.json` (`{lead_id: {date: grade}}`; a grade that does not
   fit the lead's calls stops the merge). Earlier grades carry forward for leads with no new activity.

```bash
.venv/bin/python -m analytics.collection_daily merge $D 2026-11-17
```

Every time in the reports is measured against when the data was read (the earliest weekend fetch), not the clock.

The review part of each PDF covers the last working day (`review.last_working_day`): a Monday report reviews Friday, the
day the last list was made for, not Sunday (changed 21 Dec 2026). Working days are Monday to Friday except the work
calendar in `review.py` (from the HR mail, 22 Dec 2026): December off on Tue 1 and Fri 25, and working every day from Sat 26
to Thu 31 Dec. Add the next month's off days and working weekends there when the mail arrives.

4. Build the morning list for the next day:

```bash
.venv/bin/python -m analytics.collection_daily morning $D 2026-11-18 exports/collection_daily
```

One workbook per team (Mayur's team, Anmol's team), each with Team summary (open leads per caller by group, and the
48-hour table per caller), How to use, and one sheet per caller. `plan_<day>.json` (both teams) is kept for the
end-of-day update. The list uses each lead's latest grade made on or before the day the data was read.

**A new grading field** (such as `iit_pitch`, added 18 Nov 2026): regrade every open lead once, running `prepare`
without `--since`; a grade made before the field existed shows "Not read yet".

**A refresh during the day:** copy the previous run's `judgements.json` into the new run folder, run `prepare` with
`--since` set to the previous read time so only leads with new activity get a timeline, grade those, `merge` under
today's date and build again.

Pass the previous run folder as `--prev` too. The dialer can sync a call to LeadSquared hours after it was made, dated
before the previous read, so `--since` alone misses it (8 Dec 2026: 17 leads, 6 of them graded "not connected" after a
real talk). With `--prev`, every lead with a call the previous run did not have is graded again, and so is any lead
whose latest grade no longer fits its calls.

## The team PDF for the AD and team leaders (agreed 19 Nov 2026)

One PDF per team, built after the morning lists, from the same run: the previous day's review (scorecard, what the list
asked vs what happened, each caller's numbers, leads not called or not reached, missed opportunities, points for the
huddle), priority leads for today (payment promised, loans in progress, refund or cancel risk), the TL's checks by time,
the team overview, each caller's feedback card (went well, fix, their three for today), the 48-hour tracker, money
against the 85% target from the pool sheet MIS and the payment pipeline, objections and the IIT add-on, cold and
waiting leads, records to fix, and the day's routine.

1. Download the pool sheet into the run folder as `bootcamp_pool.xlsx` (`integrations.gsheets.download_xlsx`).
2. Write the caller day files and have readers write the feedback with `docs/collection_feedback_brief.md`
   (`analytics.collection_daily.review.digests`, outputs `<run_dir>/feedback/out<n>.json`).
3. Build, passing the previous day's plan and a one-line transcript note:

```bash
.venv/bin/python -m analytics.collection_daily.pdf $D 2026-11-19 exports/collection_daily/plan_2026-11-18.json exports/collection_daily "Salesa transcripts: …"
```

## Management report for Puja Malik and Anmol Gakhar (sample 25 Nov 2026)

At most three pages, plain sentences, no lead lists, this month's bootcamps only (the user, 25 Nov: no older months,
no extra Excel, "keep the language simple", "don't stuff data"). Page 1: what to do today (five points from fixed
rules), this month so far, and what worked and what did not since yesterday morning. Page 2: each team leader's team
against its aims (measures as rows, TLs as columns), money waiting on a decision, money still to collect by bootcamp.
Page 3: callers who need attention (each reason in a sentence), compliance, records to fix, what leads are telling us.
The money views follow Puja's own daily analysis (8 Oct 2026).

- **Checked before it is written** (`analytics/collection_daily/checks.py`): every number shared with this morning's
  TL reports is read back from their HTML (open leads, enrolled, calls and real talks per TL and per caller, the
  48-hour score, promised-by-today count and rupees, paid-in-full count, call-backs kept, missed calls), the open
  leads and statuses are compared with the morning plan file, the pool sheet's totals with its MIS tab, and the
  bootcamp table and money received are added up again. Any difference stops the build and prints it.
- "Money received since yesterday 09:10" = the rise in "money received" between yesterday's and today's morning
  downloads of the pool sheet, per lead in both (matched by phone and bootcamp across every month, because the 23 and
  24 Nov sheets had ~130 rows with a mistyped year). It shows when finance entered the payment.
- Sheet problems (impossible dates) are stated in an amber box at the top.
- Bootcamps held under 7 days ago are not called "lowest recovery" or "no payment".
- Compliance lists only calls checked against their transcript, from a small JSON file (`[{side, caller, date, what}]`).

```bash
.venv/bin/python -m analytics.collection_daily.management data/coll_daily/<day> <day> data/coll_daily/<day-1>/bootcamp_pool.xlsx data/coll_daily/<day-7>/bootcamp_pool.xlsx exports/collection_daily --compliance <checked.json>
```

Frequency, delivery and whether compliance stays in are still with the user.

## Mayur's team: enrolments from the team's enrolment sheet (26 Nov 2026)

LeadSquared's Course Enrolled stage is updated late for Mayur's team, so its enrolments also come from the team's live
enrolment sheet (November tab "Changemaker", plus "Changemakers_oct" for the October bootcamps). Download it into the
run folder before `prepare`:

```bash
.venv/bin/python -m analytics.collection_daily.enrolments $D
```

A Mayur lead is enrolled when the sheet has a collection balance payment for it (bootcamp or community; booking fees
and new sales do not count) or LeadSquared shows it enrolled, from the earlier date. On 25 Nov data neither source was
complete alone: the sheet had 18 payments LeadSquared did not show yet, and missed some enrolments the pool sheet
confirms paid. Leads where the two disagree are listed under records to fix (TL report) and counted in the
where-to-act report. Anmol's team keeps LeadSquared only.

The month tabs are found by their columns, not their names (`enrolments.read_month_tabs`): on 4 Dec 2026 the team
started December in "Changemaker" and moved November to "Changemaker - nov". Tabs read: every month tab from
November on, plus "Changemakers_oct"; September's tab is left out.

## Follow-ups agreed on calls, and team cover (27 Nov 2026)

- A follow-up is a call-back saved in LeadSquared after a talk, or, when none is saved for that talk, the next call
  time the readers found in its transcript or a Note (`followup_at` in a grade, `facts.with_agreed`). Both are kept
  as set out at the top (a saved time by the 2-hour window, an agreed one by any call that day) and count everywhere follow-ups are counted. "Next
  call time saved in LeadSquared" stays a separate measure.
- While a TL is away, `data/coll_daily/cover.json` (git-ignored) moves their callers to another TL:
  `{"caller": {"tl": "...", "from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}}`. Leave days are in `data/coll_daily/leave.json`.

## A new month: this month first, last month's open leads at the bottom (2 Dec 2026)

The user, 2 Dec 2026: "Dec MIS has been added to the pool sheet. For the next report, start from the new month. Any
pending/hot/warm leads from the previous month should be kept at the bottom of the report."

- **A lead's month is the pool sheet's month** for its bootcamp (`facts.pool_months`, kept in `pool_months.json` in the
  run folder), not the bootcamp's date: the sheet files a month's last bootcamps under the next month (24 and 31 Oct
  under November, 28 Nov under December). A community lead's month is its booking month. The run's month is the
  month of its latest bootcamp (`facts.collection_month`); leads of an earlier month are marked `earlier`.
- **Call list:** each caller's sheet lists this month's leads first, then a divider row and the earlier months' open
  leads, in the same order of groups. `plan_<day>.json` keeps every open lead, with `earlier`.
- **Team leader PDFs:** the tiles, the lists, the 48-hour score and the money pages are this month's; the last section
  lists the earlier months' open leads (money due today, call-backs, leads about to drop, paid in full per the sheet,
  then the rest, Hot first). Yesterday's calls still count on every open collection lead.
- **Where to act:** this month's figures; money received counts both months' bootcamps; the last point of "What to do
  today" is last month's money due today; the closing section gives last month's open leads per team leader and the
  five bootcamps with the most money still to collect.
- **When the MIS tab is behind the Mastersheet** (a new month's MIS showed 0 of 101 recovered on 2 Dec while the
  Mastersheet had 26), that team's month figures are counted from the Mastersheet the way the MIS counts them
  (`management.month_mis`; identical to November's MIS wherever it was up to date), and both reports say so.
- Fetch the community sheet with both months in `community/months.json` (for example `["2026-11", "2026-12"]`), so last
  month's open community leads stay on the lists.

## Community leads (added 21 Nov 2026)

The lists and PDFs also carry community collection leads, named "Lead (Community)". Put them in the run folder's
`community/` before `prepare`:

```bash
PYTHONPATH=. .venv/bin/python -m scripts.fetch_collections $D/community 2026-10
```

Then write `$D/community/months.json` (booking months, e.g. `["2026-11"]`) and `$D/community/ids.json` (the matched
lead ids of those months, from `analytics.community_cycle.sheet_rows`), fetch their histories with
`scripts/fetch_lead_histories.py $D/community/ids.json $D/community/hist.jsonl`, and add `$D/community/ids.json` to
the Notes fetch. A community lead counts from its booking date; its money is the community sheet's own.

## No Excel files from 10 Dec 2026

The user, 9 Dec 2026: no xlsx files from 10 Dec. Run `morning` with `--no-xlsx`: it writes only the day's plan
(`plan_<day>.json`, which the next day's review reads), no call-list workbooks; send PDFs only.

## Anmol's team structure (9 Dec 2026)

The user, 9 Dec 2026: Aditya Chugh's team (Dheeraj, Rahul, Shweta, Chandana, Mimansa) and Shivam Sharma's team
(Anurita, Aleena, Abhinav, Mayank, Kumar Sambhavam Pandey) do collections and call the bootcamps' chat and
failed-payment leads; Nancy Bajaj's team (Yashika, Nikita, Ankita, Akanksha Anand, Ekta Dixit, Arpita) does
collections and sales. The TL PDFs follow this roster (`PUJA_TLS` in `analytics/collection_scorecard.py`), then the
LeadSquared sub-group for anyone not on it. The calling team (LeadSquared group "ID ANMOL": Dibya Shankar Jha,
Deepak Kumar Singh, Ritik Pathak, Nirbhay, Vijay Verma) sells the Independent Director course only. Dibya's open
collection leads stay in Shivam Sharma's report (`cover.json`) until they are reassigned.

### Chat and failed-payment leads, sales leads, the calling team's report

The user, 9 Dec 2026: the calling team's report is "like the collection report", with a caller-wise list and the Hot
and warm leads' status; Nancy's report has separate sections for collection and sales; Aditya's and Shivam's carry the
chat and failed-payment leads (the sheet in `CHATFAIL_SHEET_ID`, the same leads marked `chatfail` in LeadSquared's
Company field). `analytics/collection_daily/extra.py` builds them in the collection lead's shape with a `kind`:

- `chatfail`: each sheet row joined to its LeadSquared lead by phone, under the LeadSquared owner (or the sheet's
  Assigned Owner when the owner is outside Anmol's team), counted from the sheet's date; done on Course Enrolled or the
  sheet's Recovered, closed on a lost stage or the sheet's Drop.
- `sales`: open leads owned by the calling team (Independent Director course only; leads of other courses are counted
  in the PDF's data note, not listed) and by Nancy's team, that are being worked: given to the caller, dialled or due a
  call-back in the last 7 days, or talked to in the last 30. Calls count from 30 days back.

Fetch: `python scripts/fetch_extra_leads.py <run_dir>`, then `scripts/fetch_lead_histories.py <run_dir>/extra/ids.json
<run_dir>/extra/hist.jsonl`, and add `extra/ids.json` to the Notes fetch. `facts.collect(..., extras=True)` adds them;
without it (the where-to-act report, the trend pages) only collection leads are read, so no collection figure changes.
`prepare` grades the ones nobody has talked to, with no Notes, without a reader (Not connected, or Call-back requested
when a call-back is saved: `grade/out_auto.json`); the rest get timelines with a TYPE line for the readers. The call
lists put each caller's collection leads first, then chat/failed-payment, then sales leads, each under its own heading;
the team summary's tables stay on collection leads. Each collection PDF ends with a page per kind (caller-wise list,
Hot and warm leads). The calling team gets its PDF:

    python -m analytics.collection_daily.sales_pdf <run_dir> <day> <previous plan.json> <out_dir> ["transcripts note"]

Its caller feedback is read from `feedback/calling/out*.json` (a caller can be in a collection team as well). Every lead
list in it (will pay today, call-backs for today, follow-ups not called, Hot and warm leads, the 48-hour tracker) is
grouped by caller, a heading row per caller with the count (the user, 11 Dec 2026).

## A month's folder holds every bootcamp day (fixed 18 Dec 2026)

The December folder (`w6`, fetched for the whole month) gained the 12 Dec bootcamps on 15 Dec. `facts.weekends` kept
only folders with a single bootcamp day, so from 15 to 18 Dec the 5 Dec and 12 Dec bootcamp leads were missing from
both teams' call lists and caller numbers (money was right: it comes from the pool sheet). Each bootcamp day in a
folder is now its own entry.

## Weekly review (sample 18 Dec 2026, Mayur's team)

About ten pages, in this order:
1. The month's recovery against the start of the week, money and leads recovered or dropped between two sheet
   downloads, dials and real talks day by day, and what to act on next week.
2. Each head (bootcamp and community collections): open leads, dials, real talks, follow-ups kept, leads' calls
   returned the same day, LeadSquared enrolments, newly recovered and money this week, the month's recovery and what
   is still due. Then how recovered leads paid (one shot, instalments, EMI, loan), per head and per caller.
3. Each caller's effort and quality, and how closely each followed the daily report (priority leads on each day's
   list dialled that day, the feedback card's named to-dos, the 48-hour clock).
4. The team's list follow-through by group, and notes on the numbers.
5. The leads behind every missed follow-up (time due, saved or agreed, the next dial, the lead now) and every lead's
   call not returned the same day (when the lead called, the first call back, the lead now), by caller.
6. A report card: per caller, each area marked Good / OK / Poor against this report's own bars, a grade A–D and one
   focus for next week.

    python -m analytics.collection_daily.weekly <run_dir> <last day> <start-of-week pool.xlsx> <out_dir> [--side Mayur]

For Puja's (Anmol's) team pass `--side "Puja / Anmol"`. Only collection leads count: the sales and chat-failure leads
that team's daily lists also carry stay out of the review.

The week is the seven days ending on the last day. Each day's list is `exports/collection_daily/plan_<day>.json`; the
cards are `<runs>/<day>/feedback/out*.json`. A lead on a list three days counts three times; a lead that has left the
team since is left out and counted in the notes. Community money compares `community/community.xlsx` of the run with
the one beside the start-of-week pool sheet.

Payment modes (added 18 Dec 2026): the sheets mark both EMI and loans "disbursed" with the financier's name. EMI here
is PayU and Shopse (card and cardless EMI, `EMI_PARTNERS`); every other financier is a loan; instalments are
LawSikho's own part payments. To be confirmed with the user. The third head, fresh leads, is left out until it is
agreed which leads count as fresh.

## Bootcamp coverage guard (added 18 Dec 2026)

After the 5 Dec and 12 Dec bootcamps fell out of both teams' reports from 15 to 18 Dec, `prepare` and `morning`
check every run before anything is graded or listed (`analytics/collection_daily/coverage.py`;
`python -m analytics.collection_daily.coverage <run_dir>` runs it alone):

- **Stops** when a bootcamp's tagged leads with the teams' callers were downloaded (counted straight from each
  folder's `tagged_leads.json`) but half or more are missing from the reports, or when a bootcamp in the pool sheet
  (collection month and the month before) has no tagged leads downloaded at all although LeadSquared has a
  Bootcamp collections tag for its date.
- **Lists, not stops,** a pool-sheet bootcamp LeadSquared has no tag for yet. Tags are made after a bootcamp ends
  (12 Dec was tagged on 15 Dec; on 21 Dec the 19–21 Dec bootcamp was in the sheet, untagged). Each folder's
  `meta.json` keeps `tag_days`, every bootcamp day LeadSquared has a tag for; a run whose folders predate it stops
  as before.
- **Lists** a smaller gap (5+ leads and 5%+) between the pool sheet and the reports per team and bootcamp, so the
  report notes can explain it; a new bootcamp still with the AD shows up here too.
- `facts.weekends` stops on a bootcamp tag with no readable date instead of skipping it.

Run alone on 18 Dec it lists two Puja / Anmol gaps: 31 Oct (54 of the sheet's 64) and 28 Nov (49 of 58).
