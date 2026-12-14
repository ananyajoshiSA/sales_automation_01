# discovery-audit-module (Discovery call audit)

Reference name: **discovery-audit-module**. Code: `analytics/discovery_audit_module/` (Python needs underscores), run as
`python -m analytics.discovery_audit_module`. Use this name when asking for changes to this audit.

Every morning, for the day before: every lead (all teams) whose LeadSquared stage changed to
"Discovery Call Done", with that day's calls **up to the moment of the stage change** by the counsellor who moved the lead, read together by Claude against
`analytics/discovery_audit_module/prompts/final_prompt_oct_2026.txt` (relaxed conversion score, IIT check, red flags).
One reading gives both the 16-column sheet row and a 7-section feedback PDF, so they never disagree.

Lever: conversation quality. Readers are team leaders: coach callers on compliance and discovery gaps, and follow up on
leads moved without a call.

## Run

```bash
python -m analytics.discovery_audit_module fetch 2026-11-13      # leads, calls, transcripts, reading packs
# Claude (or its helper readers) reads each pack: data/discovery_audit/<day>/reading/INSTRUCTIONS.md
python -m analytics.discovery_audit_module check 2026-11-13 data/discovery_audit/2026-11-13/reading/results/<key>.json
python -m analytics.discovery_audit_module review prepare 2026-11-13   # second reading of compliance: review/in_NN.json -> out_NN.json (14 leads per reviewer)
python -m analytics.discovery_audit_module review apply 2026-11-13
python -m analytics.discovery_audit_module status 2026-11-13
python -m analytics.discovery_audit_module build 2026-11-13      # workbook, PDFs, ZIP, CSV -> reports folder
```

## Daily runs: never stall, never hold the whole email (20 Nov 2026)

On 18 and 19 Nov the daily run asked the owner a question in a pop-up, which froze the run; the chat restarted while
it waited, so 18 Nov went out a day late and 17 Nov not at all. From now on:

- **Ask in a plain message, never a pop-up**, and keep going.
- **Something only the owner can decide** (for example many leads moved in one batch by one person): mark those leads
  under review, build and email on time, then ask.
  ```bash
  python -m analytics.discovery_audit_module hold <day> --reason "moved in one batch by X, 13:04-13:41" --moved-between 13:04-13:41
  python -m analytics.discovery_audit_module hold <day> KEY ... --reason "..."   # or name lead keys
  python -m analytics.discovery_audit_module hold <day> --list | --clear [KEY ...]
  ```
  `--moved-between` (IST, to the minute) takes only the leads moved without a call (the "Moved without a call" tab). Held rows get Review status
  "UNDER REVIEW: <reason>" and "What to do: Don't act yet" on every tab, amber shading, a note on the Summary tab and an
  amber box opening the summary PDF; their tab is split into final and under-review tables. After the owner's answer,
  `hold --clear` (or change the data), build again and send the corrected copy with `--resend`.
- **Missed days:** do yesterday first, then any missed day, oldest first. A day older than yesterday is labelled LATE
  in the PDF, the Summary tab and the email.
- **The email warns too:** `build` writes `data/discovery_audit/<day>/attention.txt` (empty on a normal day; rewritten every build).
  Always pass it: `scripts/email_report.py <files> --to-list discovery_audit --attention-file data/discovery_audit/<day>/attention.txt`.
  When it has text, the subject starts "⚠ NEEDS ATTENTION:" and the note opens the email; otherwise the email is unchanged.

## How leads are found

LeadSquared has no company-wide stage-change list (the bulk read of event 3002 returns no rows) and about 5,000
leads sit in the stage, so the job reads the day's calls and the day before (bulk, both directions), lists leads now
in Discovery Call Done or a later pipeline stage edited since the day, and reads the stage history of leads in both.
A lead counts when it moved into the stage during the IST day. Its calls that day up to the moment of the move are
audited (a call in progress at that moment counts); calls after the move are follow-ups and are never read. The
discovery call and the move happen on the same day (user rule, 14 Nov 2026), so a lead with no answered call of 30+ s
before the move that day is not scored: it goes on the "Moved without a call" tab with its last real call before the
move (that day or the day before) and its first one after it.

Which counsellor (user rule, 3 Dec 2026: "I make the call and I tag"): only the calls of the counsellor who moved the
lead are combined and scored, read together as one conversation, so what they said in any of their calls counts. That
tagger is the person LeadSquared names on the stage change or, when it says "System", whoever submitted the dynamic
form behind it. Their calls are scored when they had a conversation with the lead before the change; otherwise (a team
leader's batch move, or no form record) the caller of the last conversation before it. "System" means the counsellor submitted the dynamic form and automation 492 moved the stage seconds later; the form record names no one, but the same submission writes an "Initial Enquiry Conversation" record (event 103) whose CreatedByName is the counsellor, so that is the tagger (read once per such lead, `forms.json`; checked 3 Dec 2026: the same form, automation and record are behind "System" moves into this stage). Another counsellor's calls that day come first as CONTEXT, NOT SCORED (never scored, flagged or
coached on). Answered calls under 2 minutes with no transcript are left out of the reader's text and the PDF (nothing
to read; listing them made the PDF call things missing that the call with a transcript covered).

## Rules

- LeadSquared is only read, through the admission gate. Avoid the Elite job times (07:15, 13:45, 16:45, 21:20 IST).
- Transcripts: Salesa, by each call's own number plus the lead's Phone and Mobile, in runs of at most 90 numbers.
  Matched to LeadSquared calls with `match_to_calls`.
- Credit: the caller on the call records. The tagger (above) only decides whose calls are scored; a call with no
  caller is "Unverified".
- Scores are computed by code from the reader's five subscores. The sheet's Conversion Potential is written in full
  (High, Medium, Low) on the relaxed rule with the lines the user set on 9 Dec 2026: High from 6.0, Medium 4.5 to 5.9,
  Low below 4.5 (the prompt's 6.5 / 4.0 put over 70% of leads in Medium). A strict column and the PDF's score out of
  10 use the strict objections rule (High/HOT from 7.0).
- IIT pitch (`iit_pitch`, code in `analytics/discovery_audit_module/iit.py`): the counsellor must say "iHUB IIT
  Roorkee" every time. The reader lists each mention without iHUB (exact words, checked like every quote; the call;
  what to say instead), and IIT Compliance must agree (one such mention = Non-Compliant). The lead PDF shows it under
  the compliance flag; never mentioned = "IIT COURSE NOT PITCHED" in bold red. The summary PDF and workbook carry an
  IIT pitch column, and the team leaders' line names who did not pitch it or pitched it wrongly.
- Every quote must match the transcripts word for word (`check`); every compliance decision gets a second reading.
- Statuses: ANALYZED, PENDING_ANALYSIS, ANALYSIS_FAILED, TRANSCRIPT_NOT_FOUND (carried into the next two runs, then marked final: 3 tries in all),
  MOVED_WITHOUT_CALL. Every lead appears in the workbook: the audit tab, "Moved without a call", or "Needs a Check"
  (plain "What happened" and "What to do" columns).
- A result's `.ok` mark covers the result and the calls it was read from, so a lead whose calls change is read again.
- No closer-facing content beyond the prompt's own Closer Briefing column.
- Lead details stay in `data/discovery_audit/` (git-ignored); the per-caller trend history is
  `data/discovery_audit/history.jsonl`.
- The PDF layout follows the original chat's 7-section report; its exact PDF prompt is not in the repo yet, so the
  HOT/WARM/COLD cut-offs are provisional.
