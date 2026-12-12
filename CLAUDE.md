# Project instructions

## Mission

This repo exists for one goal: **Revenue Boost**. Raise course revenue by turning more of the leads already
in LeadSquared into first-time enrolments, with the same calling team. Read [GOAL.md](GOAL.md) before
starting any task. It holds the targets (T0–T7), the leak map (L1–L13), the revenue-loss method, the
levers, the gaps (G1–G9) and the open decisions.

Before building anything, answer: *which lever does this move (speed to lead, productive dialling,
returning leads' calls, calling the right leads first, conversation quality), and how will we see it in
enrolments?* If the answer is "none", say so and ask before building.

When choosing what to work on next, go in gap order unless told otherwise: G1 (payment data) unblocks
every rupee figure; G2 (automated nightly call plan) is the biggest daily-use win; G7–G8 (lead ledger and
revenue-loss report) find and price every leak.

Any number about lost leads or lost revenue must follow GOAL.md section 5: one primary leak per lead, a
range with every figure, a 20-lead hand check before a leak is priced, and reconciliation to the
LeadSquared lead count.

## Repo map

| Path | What it is |
|---|---|
| `integrations/` | API clients: `leadsquared` (CRM), `transcripts` (Salesa), `zipteams`; read-only `google_ads`, `meta_ads`, `zoom` (attendance), `timepay` (AI voice-agent logs), `growthx` (funnel leads and bootcamp checkouts); `env.py` loads `.env` |
| `scripts/` | Bulk fetchers (IST date ranges → JSON/JSONL in `data/`), `build_plan_pdf.py`, `state_sync.py` (a team chat's working files saved to a private Drive folder and loaded back after a machine reset, [docs/state_sync.md](docs/state_sync.md)) |
| `analytics/` | Reports: the daily `team_performance` report (rules in `docs/report/`), `call_integrity`, `nightly_plan` / `call_plan`, `coaching`, `revenue`, `lost_leads`, `tier_outcomes`, `team_report`, `team_compare`, `fresh_leads`, `lead_priority`, `dnp_report`, `accountability` (who really assigned or transferred each lead, [docs/accountability.md](docs/accountability.md)), `enrolment_store` (first enrolments read from LeadSquared once and kept); shared definitions in `definitions.py`. Guide: [docs/revenue_plan.md](docs/revenue_plan.md) |
| `analytics/daily_plan/` | The scheduled 09:00 report (previous day's review + today's call plan, PDF and workbook) and the 14:00 / 17:00 status checks; email when SMTP settings exist. Runbook: [docs/daily_plan.md](docs/daily_plan.md) |
| `analytics/convintel/` | Conversation intelligence (additive): every call inventoried with a status until its transcript is analysed, the 3-minute REAL_CALL rule (this module only), every transcript read by Claude itself (no model API, no keyword rules), possibly-not-real call flags, team analytics, snapshots and an offline HTML page (`page/`). `python -m analytics.convintel status`. Guide: [docs/conversation_intelligence.md](docs/conversation_intelligence.md) |
| `analytics/discovery_audit_module/` | **discovery-audit-module**: the daily discovery call audit: leads moved to "Discovery Call Done" the day before (all teams), every call of that day read by Claude against the audit prompt in `prompts/`; workbook + 7-section PDF per lead. `python -m analytics.discovery_audit_module fetch DAY`. Guide: [docs/discovery_audit_module.md](docs/discovery_audit_module.md) |
| `analytics/followup_audit_module/` | **followup-audit-module**: the daily follow-up call audit: leads moved to "Follow Up For Closure" the day before (all teams), the follow-up calls of the counsellor who moved them, up to the move, read together by Claude against the same audit prompt (unchanged; the window goes in its Custom Instructions); workbook + 7-section PDF per lead. `python -m analytics.followup_audit_module fetch DAY`. Guide: [docs/followup_audit_module.md](docs/followup_audit_module.md) |
| `scripts/truecaller/` | Truecaller name suggester (ready-to-run zip: `python -m scripts.truecaller.bundle`): a local dashboard that suggests the company name on Truecaller for the company's **own** calling numbers only (every run is checked against `data/truecaller/own_numbers.txt`); runs on a computer with Chrome, never in a cloud session; Selenium and Flask from `requirements-truecaller.txt`. `python -m scripts.truecaller`. Guide: [docs/truecaller.md](docs/truecaller.md) |
| `tests/` | pytest (HTTP mocked with `responses`) |

The Cloudflare dashboard (Worker, D1, `scripts/d1_backfill.py`, `analytics/convintel/d1push.py`) was removed on
15 Oct 2026 at the user's request: the dashboard is not required. Don't rebuild it unless asked.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest                     # Python tests
```

Run the relevant tests before every commit. Add or update a test with every behaviour change.

## Definitions — one meaning everywhere

These are shared by every Python report (`analytics/definitions.py`). Change them in the code and in GOAL.md
together, or not at all.

- **First-time enrolment:** the lead's first ever stage change to *Course Enrolled*, credited to the owner.
  Re-tagged existing students never count.
- **Working day:** 20+ outbound dials. **Real conversation:** answered and 120+ seconds.
- **Team:** the first group LeadSquared lists for a user that is not a calling-software group (a name with the word
  Acefone or Mcube): `team_of` in `analytics/definitions.py`.
- **Lagging caller:** below 70% of the team median (whole account if the team has < 3 callers) on 2+
  measures over 2+ working days, at least one of dials, real conversations or talk time.
- **Dialer issue:** 50%+ of dials end in `CallFailure`. Such a caller is never marked lagging.
- **Data-gap alarm:** last hour's dials < 30% of the same hour's median over the previous 7 days.
- **Zipteams notes** (activity 237) are attributed to the lead's last answered call.

## Rules

**Data and judgement**
- Zipteams intent is one input, never the answer. Where Zipteams and LeadSquared disagree, flag it.
- Fix the dialer before judging the caller.
- Every time shown to people is IST. Take `IST`, `utc()` and the clock from `integrations/timeutil.py`;
  a test fails on a second IST or a zoneless `datetime.now()`. Details: [docs/timezone_issues.md](docs/timezone_issues.md).
  - A call starts at its `CreatedOn` (UTC). Never read a call note's `StartTime`: one copy is UTC, the other IST,
    and neither is labelled.
  - LeadSquared's activity date filter is on `ModifiedOn`, so fetch calls, notes and payments for days with
    `iter_activities_started`, which reads 3 days of later edits and keeps activities by `CreatedOn`. It also
    reads each window in one page, because paging through a large result skips a few rows.
  - Each Zipteams note is written as its call ends; `analytics/zip_calls.py` keeps the analysis on that call,
    including a call that ends after midnight.
  - Transcript API clocks can be 5 h 30 min off in either direction. Place a transcript on a day only through
    `match_to_calls`, which takes the time from its LeadSquared call.
- Count each call once.
- Never invent numbers, targets or probabilities. Label estimates as estimates (as the call-plan PDF does).
  `analytics.revenue` reads payment activities (event 213), but the API returned none for 5–8 Oct 2026;
  until payments come through, report enrolments and say so.

**Live systems**
- Treat LeadSquared, Zipteams, TimePay, Zoom and the ad accounts as production. Reads are fine. **Any write**
  (`create_lead`, `update_lead`, `upsert_lead`, `post_activity`, any Zipteams sync, any TimePay call, WhatsApp,
  SMS or campaign change, any ad or Zoom change, any Truecaller name suggestion) needs the user's explicit go-ahead for that run.
- LeadSquared requests from Python go through the admission gate in `LeadSquaredClient.request`: at most two at once
  across all processes on the machine, 0.5 s cooldown, at most 10 requests in any 5 s (the company-wide activity read at most 1, so two machines together stay under LeadSquared's 2.5; never run three call-log fetches at once), optional budgets; a long wait or a used-up budget raises
  `AdmissionDeferred`, which fetches must stop on (and resume from), never skip past. Other machines don't
  share it, so run fetches from one machine, and don't bypass the client.
  [docs/leadsquared_load_control.md](docs/leadsquared_load_control.md).
- Transcript API: at most 10 numbers per request and 9 requests per run. `TranscriptClient` enforces it;
  never raise the limit.

**Privacy and secrets**
- `data/` and `exports/` hold lead PII and are git-ignored. Never commit them, paste lead details into
  commits or PRs, or move them outside the repo.
- Credentials live only in the root `.env` (or the cloud environment's settings). Never hardcode or print a key.

## Code style

- Match the surrounding code: small modules, type hints, `from __future__ import annotations`, few
  comments that explain *why*.
- Every runnable module or script starts with a docstring that ends in its usage line
  (`python -m analytics.x <inputs> <out_dir>`).
- Keep dependencies minimal (`requests`, `openpyxl`); ask before adding one.
- Tests use small hand-built fixtures and mocked HTTP; never call a live API in tests.

## Output for people

Reports and plans are read by team leaders and callers, not engineers. Write plain language, lead with
the action, show IST times, say how fresh the data is, and name each lead's next step. Callers need
*who to call, when, and what to say*; team leaders need *who is stuck and why*.
