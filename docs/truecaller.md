# Truecaller name suggester

Puts the company name (default `addictive learning technology`) on Truecaller for **the company's own calling
numbers**, so a lead who gets our call sees who is calling rather than a stranger's name or nothing. It opens
each number's Truecaller page in Chrome, notes the name shown now, clicks **Suggest name** and submits ours.

Which lever: speed to lead and productive dialling. A call that shows a known business name is more likely to be
answered. To see it in enrolments, compare the answer rate on each number before and after its name changes.

## Rules built into the tool

- **Own numbers only.** Every run is checked against `data/truecaller/own_numbers.txt` (one number per line; `+91`,
  `91` and a leading `0` are fine), which you save from the dashboard after confirming the numbers are ours. If any number in the run is not on that list, the whole run is refused, before
  Chrome opens a page. Lead numbers and any other third-party numbers never go in this tool.
- **No hiding the automation.** Chrome runs as an ordinary automated browser. When Truecaller asks for sign-in or a
  verification check, the run pauses until you finish it in Chrome and click **Done, continue**.
- **Test run is on by default.** It fills the form and highlights Submit without clicking it. Turn it off only
  when the test looks right. Submitting names is a write to Truecaller: do a real run only when you mean to.
- At least 2 seconds between numbers, whatever the dashboard is set to.
- Each finished or stopped run is saved to `exports/truecaller/truecaller_suggestions_<time>_IST.csv` with the
  number, the old name, the result, a note and the IST time. The dashboard's **Download CSV** gives the same rows.

## Get it onto your computer

It can't run in a cloud session: it needs Google Chrome and your Truecaller sign-in.

**Easiest (no repo needed):** use the ready-to-run zip. Build it with
`python -m scripts.truecaller.bundle` (it lands in `exports/truecaller/Truecaller_Name_Suggester.zip`), unzip it
anywhere, and double-click **Start (Mac).command** or **Start (Windows).bat**. The first start installs what it
needs (about a minute); later starts are instant. The zip's `HOW TO USE.txt` has the steps below in plain words.
On a Mac, if it says the file can't be opened, right-click it, choose Open, then Open again.

**From the repo:** `pip install -r requirements-truecaller.txt`, then `python -m scripts.truecaller`
(options: `--own-numbers PATH`, `--port N`, `--no-browser`).

## Use it

The dashboard opens at `http://127.0.0.1:5055/`.

1. **Open Chrome.** Leave **Separate profile** selected and click **Open Truecaller**. The tool opens its own
   Chrome window with its own profile folder (`~/.truecaller_suggester_chrome`; Windows:
   `%LOCALAPPDATA%\TruecallerSuggesterChrome`), so your normal Chrome windows stay open. Sign in to Truecaller once
   in that window; the sign-in is kept for later runs. (**Copy my Chrome profile** copies your profile to
   `~/.truecaller_suggester_profile_copy` instead, but Chrome often doesn't carry logins across a copy.)
2. **Name to show.** Keep or change the name. Leave **Test run** on for the first try.
3. **Numbers.** Click **Upload file** and pick the numbers CSV (the number can be in any column; a header row is
   fine) or paste numbers. **The first time,** click **Save as our company numbers** and confirm: that saves them as
   the own-number list. After that, upload and run; any number not on the list is refused.
4. **Start.** Try 1–2 numbers in test run and check the Chrome window. Then turn Test run off and start again to
   submit.

If Chrome closes as soon as it opens ("Chrome instance exited"): another copy of the tool, or its Chrome window,
is still running. Close every Terminal window running the tool and every Chrome window it opened, then start
again. The tool also clears a lock left behind by a crashed Chrome. To start completely fresh, stop the tool and
delete `~/.truecaller_suggester_chrome` (you'll sign in to Truecaller again).

## Results

| Result in the dashboard | Status in the CSV | Meaning |
|---|---|---|
| Done | `Updated` | Name submitted and the form closed |
| Sent, check Chrome | `Updated (Unconfirmed)` | Submit was clicked but no confirmation was seen; check the number in Chrome |
| Test OK | `Dry Run` | Test run: form filled, not submitted |
| Skipped | `Skipped (Already Matches)` | The number already shows the name |
| Not found | `Not Found / No Suggest Button` | No result page or no Suggest name button |
| Needs you | `Needs Attention: ...` | Sign-in or verification needed; the run is paused |
| Failed | `Error` | The page didn't behave as expected; the note says where |

Truecaller treats a suggestion as a suggestion: the shown name may change only after review, or not at all. Check a
few numbers a day or two later.

## Files

| File | What it does |
|---|---|
| `scripts/truecaller/numbers.py` | Cleans numbers and checks them against the own-number list |
| `scripts/truecaller/browser.py` | Chrome profile handling and the Truecaller page steps (Selenium) |
| `scripts/truecaller/web.py` | Dashboard server, run loop, pause and resume, CSV report |
| `scripts/truecaller/dashboard.html` | The dashboard page |
| `scripts/truecaller/bundle.py` | Builds the ready-to-run zip with double-click start files |
| `requirements-truecaller.txt` | Selenium and Flask, only for this tool |
| `tests/test_truecaller.py`, `tests/test_truecaller_web.py` | Tests; the web ones skip when Flask or Selenium isn't installed |
