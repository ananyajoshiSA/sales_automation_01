# WebEngage (read only)

WebEngage sends the marketing e-mails, SMS and WhatsApp messages. This repo only **reads** its statistics:
nothing is sent, triggered or edited, and no person-level data is read.

## Setup

Two values in the root `.env` or the cloud environment's settings:

| Name | What |
|---|---|
| `WEBENGAGE_LICENSE_CODE` | Settings > Account Setup in the WebEngage dashboard (`in~...`, India data centre) |
| `WEBENGAGE_READ_API_KEY` | A Service Account key whose role has **View Dashboard** only. View User Profile, View PII and export stay off. |

The client talks to WebEngage's MCP server (`https://mcp.in.webengage.ai/mcp`). It allows only the statistics tools
in `READ_TOOLS` and refuses the per-person ones (`get_user_profile`, `get_user_activities`, `get_user_event_details`).

## Group-wise engagement report

```bash
.venv/bin/python -m analytics.webengage_engagement "Remote Work Revolution" /mnt/project-files/reports/webengage/ \
    --from 2026-11-14 --to 2026-11-16
```

It finds the campaigns whose names contain the text and that started on those IST days, links each to its journey
(the journey name ends with the audience group: BPO, Teachers, Mother Part 1, ...) and writes a workbook with
**By group**, **By message**, **Checks** and **About** tabs, plus the raw statistics as JSON next to it.
Group names are tidied by `GROUP_RULES` in `analytics/webengage_engagement.py`; any other journey falls back to the
last ` - ` part of its name. A FAIL in Checks exits with code 3.

The 14–16 Nov webinar (27 e-mails) took about 70 seconds: each campaign needs one extra read to find its journey.

## What we know (10 Dec 2026)

- Open rate and click rate are opens or clicks / delivered; mail apps that preload images inflate opens.
- Conversions were 0 on every webinar e-mail checked: no conversion goal is set on those campaigns.
- Only 10 WhatsApp campaigns exist in this account, all tests (newest Dec 2025).
- Month-long channel overview reports took longer than 90 s; keep reads small.
- `search_campaigns_with_stats` ignored `start_date_from` for e-mails, so the report filters dates itself.
