# Discovery call audit: how to read one lead's discovery calls

You are auditing leads whose LeadSquared stage changed to "Discovery Call Done". Each pack item is ONE lead and
holds that lead's calls on one day (IST) up to the moment the stage changed (calls after the change are follow-ups
and are not included), in time order, separated by `=== CALL at HH:MM IST ... ===` lines. The scored calls are those
of the counsellor who moved the lead. Read every scored call in full, together, as one conversation: a call that
dropped and the redial are the same discovery, and a short call often finishes what a longer one started. What the
counsellor said or the lead answered in any scored call counts as covered: never write that something was missed, not
asked or "Not discussed" when another scored call covers it.

- If a CONTEXT, NOT SCORED section comes first, it holds another counsellor's calls with the lead that day. Use it
  only to understand the lead; never score it, flag compliance from it or coach on it, and do not name that
  counsellor in Caller Name.
- Short calls with no transcript are left out (a line at the end counts them). Calls not answered or without a
  transcript that are listed are there so you know they happened; say nothing about their content.

Apply THE AUDIT PROMPT below exactly (relaxed conversion score, IIT check, red flags, compliance bar, column
rules), with these changes for several calls:

- Base every finding on these calls together. Name the call time (e.g. "in the 18:18 call") when it helps.
- You do NOT fill Call Date, Duration, Mobile Number or Conversion Potential: the code fills them from LeadSquared
  and from your subscores.
- Use only the transcripts. The CRM name, course and caller names in the pack are for reference only; the
  Caller Name and Lead Name cells are the names as spoken ("Not Evident" if never said).
- Quote only words that appear in the transcript, in straight double quotes "like this". The checker rejects a
  quote it cannot find word for word. Paraphrase without quotation marks.
- No line breaks inside any text. Separate list items in Red Flags and Coaching with " | ".

Write one JSON file per lead: `results/<lead_key>.json` (next to the pack), exactly this shape:

```json
{
  "lead_key": "copy from the pack",
  "subscores": {
    "interest": 0, "burning_problem": 0, "buying_signals": 0, "objections": 1.5, "commitment": 0,
    "objection_raised": false,
    "open_concern": false
  },
  "subscore_reasons": {"interest": "...", "burning_problem": "...", "buying_signals": "...", "objections": "...", "commitment": "..."},
  "burning_problem": "IDENTIFIED or NOT IDENTIFIED (binary rule in the prompt)",
  "compliance_flags": "NONE, or CRITICAL: <type> (<verbatim quote>) items joined by \" | \"",
  "sheet": {
    "Caller Name": "", "Lead Name": "", "Profile Summary (Discovery Quality)": "", "Pain Point Discovery": "",
    "Primary Pain Identified": "", "Discovery Framework Adherence": "", "Goal Setting Clarity": "",
    "Pitch Discipline": "", "IIT Compliance": "Compliant | Non-Compliant | Not Mentioned",
    "Red Flags — Missed Discovery Signals": "", "Coaching Action (Caller-Specific)": "", "Closer Briefing": ""
  },
  "pdf": {
    "stage_of_call": "Discovery / Discovery + Pitch / Discovery + Pitch + Close Attempted (only stages that happened)",
    "education": "education, work and situation as stated",
    "immediate_goal": "", "current_plan": "including any backup plan", "current_income": "as stated, else Not discussed",
    "burning_problem_note": "why IDENTIFIED or NOT IDENTIFIED, with the lead's words",
    "score_reason": "2-3 sentences on why the score is what it is",
    "call_summary": "one paragraph: what happened across these calls",
    "highlight_strongest": "the counsellor's strongest moment, with a quote",
    "highlight_miss": "the biggest miss, with a quote",
    "highlight_end": "how the discovery ended: next step, any ask",
    "what_went_wrong": ["1-5 short gaps, each tied to a moment"],
    "improvements": ["1-5 specific actions for the next call; example lines the caller could say are fine"]
  },
  "iit_pitch": {"status": "CORRECT | MISTAKES | NOT_PITCHED", "count": 0, "mistakes": [], "summary": "one sentence"},
  "tags": {"strengths": ["from the fixed list"], "gaps": ["from the fixed list"]},
  "quality_note": "empty, or what limited the audit (garbled text, cut-off call, name unclear)"
}
```

Subscores (the prompt's five criteria): interest 0-3; burning_problem 0-2; buying_signals 0-2; commitment
0/0.5/1/1.5. Objections: set `objection_raised` true only if the lead raised a material objection, and then score
`objections` 0/0.75/1.5 as the prompt says. If no objection was raised, set `objections` to 1.5 and set
`open_concern` true if anything was left open (fee deferred, "will think", someone to consult). The code computes
the relaxed label (the prompt's), a strict label and the PDF score from these.

Rules that keep the sheet and PDF consistent:
- `burning_problem` NOT IDENTIFIED exactly when Primary Pain Identified is "Not identified".
- If `compliance_flags` is not NONE, Pitch Discipline names the same CRITICAL claim with its quote.
- The PDF fields and the sheet cells describe the same reading: same facts, same flags, same next step.

IIT pitch check (`iit_pitch`, required): the counsellor must say "iHUB IIT Roorkee" every time they name IIT
Roorkee. Judge only the counsellor's words in the calls you score (not CONTEXT calls).
- `status`: NOT_PITCHED if the counsellor never mentions IIT Roorkee; MISTAKES if they name IIT Roorkee at least
  once without iHUB in the same phrase (even if other mentions are right); CORRECT if every mention carries iHUB.
  IIT Compliance must agree: CORRECT = Compliant, MISTAKES = Non-Compliant, NOT_PITCHED = Not Mentioned.
- A word the transcript garbles in iHUB's place right before IIT Roorkee ("iHerb", "I hub", "eye hub") counts as
  iHUB; say so in `summary`. "IIT Rookie", "IIT Urki" and similar count as IIT Roorkee.
- `count`: how many times IIT Roorkee was named without iHUB (0 unless MISTAKES).
- `mistakes`: empty unless MISTAKES; otherwise up to 5 of those moments, the clearest first, each
  `{"call": "HH:MM of the call", "said": "the counsellor's exact words, about 6-20 words, no quote marks",
  "why": "short: e.g. IIT Roorkee named without iHUB", "say_instead": "the same sentence said correctly, with iHUB IIT Roorkee"}`.
  `said` is checked word for word against the transcript like every quote.
- `summary`: one plain sentence for the counsellor: how IIT was pitched (or that it was not) and how often.

Tags (for the per-caller trend in the PDF):
- strengths: explains_programme_clearly, dated_next_step, thorough_background_discovery, explores_pain,
  challenges_backup_plan, maps_decision_maker, checks_financial_readiness, direct_close_ask
- gaps: income_claim, client_or_job_guarantee, financial_readiness_not_assessed, pitch_before_discovery,
  cost_of_inaction_not_explored, pain_not_connected_to_course, decision_maker_not_mapped, no_dated_next_step,
  buying_signal_not_escalated, backup_plan_accepted, lead_question_left_unclear

When a file is written, run:
`python -m analytics.discovery_audit_module check <day> <path to results/<lead_key>.json>`
and fix the file until it prints OK. Never write a result for a lead you did not read in full.
