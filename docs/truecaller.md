# Truecaller name suggester

Puts the company name (default `addictive learning technology`) on Truecaller for **the company's own calling
numbers**, so a lead who gets our call sees who is calling rather than a stranger's name or nothing. It opens
each number's Truecaller page in Chrome, notes the name shown now, clicks **Suggest name** and submits ours.

Which lever: speed to lead and productive dialling. A call that shows a known business name is more likely to be
answered. To see it in enrolments, compare the answer rate on each number before and after its name changes.

## Rules built into the tool

- **Own numbers only.** Every run is checked against `data/truecaller/own_numbers.txt` (one number per line; `+91`,
  `91` and a leading `0` are fine). If any number in the run is not on that list, the whole run is refused, before
  Chrome opens a page. Lead numbers and any other third-party numbers never go in this tool.
- **No hiding the automation.** Chrome runs as an ordinary automated browser. When Truecaller asks for sign-in or a
  verification check, the run pauses until you finish it in Chrome and click **Done, continue**.
- **Test run is on by default.** It fills the form and highlights Submit without clicking it. Turn it off only
  when the test looks right. Submitting names is a write to Truecaller: do a real run only when you mean to.
- At least 2 seconds between numbers, whatever the dashboard is set to.
- Each finished or stopped run is saved to `exports/truecaller/truecaller_suggestions_<time>_IST.csv` with the
  number, the old name, the result, a note and the IST time. The dashboard's **Download CSV** gives the same rows.

## Set up (once, on the Mac or PC whose Chrome you will use)

It can't run in a cloud session: it needs Google Chrome and your Truecaller sign-in.

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements-truecaller.txt
```

On Windows, activate with `.venv\Scripts\activate`. Selenium downloads the matching chromedriver by itself. If macOS
blocks it ("developer cannot be verified"), allow it in System Settings, Privacy & Security, or run
`xattr -dr com.apple.quarantine ~/.cache/selenium`.

Create the own-number list, one company number per line:

```bash
mkdir -p data/truecaller && nano data/truecaller/own_numbers.txt
```

## Run

```bash
python -m scripts.truecaller
```

The dashboard opens at `http://127.0.0.1:5055/` and shows how many numbers are on the own-number list.

1. **Open Chrome.** Pick your Chrome profile and click **Open Truecaller**. The first time, the profile is copied to
   `~/.truecaller_bulk_chrome` (Windows: `%LOCALAPPDATA%\TruecallerBulkChrome`), because Chrome 136+ won't let
   automation use its main profile folder. Your normal Chrome windows stay open. Sign in to Truecaller once in the
   window that opens; the sign-in is kept for later runs.
2. **Name to show.** Keep or change the name. Leave **Test run** on for the first try.
3. **Numbers.** Paste the numbers, or upload a `.txt` or `.csv` file. Only numbers on the own-number list are
   accepted.
4. **Start.** Try 1–2 numbers in test run and check the Chrome window. Then turn Test run off and run the list.

Options: `--own-numbers PATH` for another list, `--port N`, `--no-browser`.

To start again with a clean Chrome copy: stop the server (Ctrl+C) and delete `~/.truecaller_bulk_chrome`.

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
| `requirements-truecaller.txt` | Selenium and Flask, only for this tool |
| `tests/test_truecaller.py`, `tests/test_truecaller_web.py` | Tests; the web ones skip when Flask or Selenium isn't installed |
