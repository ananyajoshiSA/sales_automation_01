"""Build the ready-to-run Truecaller name suggester folder as a zip, for a Mac or PC without this repo.

The zip holds the tool, the clock helpers it uses, a double-click start file for Mac and for Windows (each sets
itself up on first run), and plain instructions. Unzip it anywhere and double-click the start file.

    python -m scripts.truecaller.bundle [exports/truecaller/Truecaller_Name_Suggester.zip]
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from scripts.truecaller.numbers import ROOT

FOLDER = "Truecaller Name Suggester"
DEFAULT_OUT = ROOT / "exports" / "truecaller" / "Truecaller_Name_Suggester.zip"
TOOL_FILES = ["__init__.py", "__main__.py", "browser.py", "numbers.py", "web.py", "dashboard.html"]

REQUIREMENTS = "selenium>=4.20.0\nflask>=3.0.0\n"

INTEGRATIONS_INIT = '"""Only the clock helpers travel with the Truecaller name suggester."""\n'

MAC_START = """#!/bin/bash
# Double-click to start the Truecaller name suggester. The first start sets it up (about a minute).
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "First start: setting up. This takes about a minute..."
  if ! python3 -m venv .venv; then
    echo ""
    echo "Python 3 is not installed. Install it from https://www.python.org/downloads/ and double-click this file again."
    read -r -p "Press Enter to close."
    exit 1
  fi
  if ! .venv/bin/python -m pip install -q -r requirements.txt; then
    rm -rf .venv
    echo ""
    echo "Setup could not download what it needs. Check the internet connection and double-click this file again."
    read -r -p "Press Enter to close."
    exit 1
  fi
fi
echo "Starting. The dashboard opens in your browser. Keep this window open while you use it."
.venv/bin/python -m scripts.truecaller
"""

WINDOWS_START = """@echo off
rem Double-click to start the Truecaller name suggester. The first start sets it up (about a minute).
cd /d "%~dp0"
if not exist .venv\\Scripts\\python.exe (
  echo First start: setting up. This takes about a minute...
  python -m venv .venv || (echo Python 3 is not installed. Install it from https://www.python.org/downloads/ and try again. & pause & exit /b 1)
  .venv\\Scripts\\python -m pip install -q -r requirements.txt || (rmdir /s /q .venv & echo Setup could not download what it needs. Check the internet and try again. & pause & exit /b 1)
)
echo Starting. The dashboard opens in your browser. Keep this window open while you use it.
.venv\\Scripts\\python -m scripts.truecaller
pause
"""

HOW_TO = """TRUECALLER NAME SUGGESTER: HOW TO USE
=====================================

It shows our company name on Truecaller for OUR OWN calling numbers.
Never use it for lead or customer numbers: it will refuse numbers that are not on our saved list.

You need: Google Chrome, and a Truecaller account to sign in with.


START IT
--------
Mac:      double-click "Start (Mac).command".
          If the Mac says it can't be opened: right-click the file, choose Open, then Open again.
          If it asks to install "command line developer tools", click Install, wait, then double-click again.
Windows:  double-click "Start (Windows).bat".

The first start takes about a minute to set itself up. Then the dashboard opens in your browser.
Keep the black window open while you use the tool. Close it when you are done.


USE IT (the dashboard has the same 4 steps)
-------------------------------------------
Step 01  Leave "Separate profile" selected and click "Open Truecaller".
         A new Chrome window opens. Sign in to Truecaller there (only the first time).
         Your own Chrome windows can stay open.

Step 02  Check the name to show (default: addictive learning technology).
         Leave "Test run" ON for your first try.

Step 03  Click "Upload file" and choose your numbers CSV (or paste the numbers, one per line).
         The FIRST time only: click "Save as our company numbers" and confirm.
         This tells the tool these numbers belong to the company. Next time, just upload and run.

Step 04  Click "Start". Watch the Chrome window.
         In a test run the name is filled in but NOT submitted (the Submit button is outlined in green).
         If it looks right: turn "Test run" OFF in step 02 and click "Start" again to submit for real.

If Chrome closes as soon as it opens ("Chrome instance exited"): another copy of the tool is still
running. Close every Terminal window running the tool and the Chrome window it opened, then start again.

If Truecaller asks you to sign in or prove you're human, the run pauses.
Finish it in the Chrome window, then click "Done, continue" in the dashboard.


RESULTS
-------
Each run is saved in the "exports/truecaller" folder inside this folder (times in IST).
"Download CSV" in the dashboard gives the same file.
Truecaller reviews suggestions, so a name can take a day or two to show, or may not be accepted.
Check a few numbers on Truecaller a day or two later.


WHAT YOUR NUMBERS FILE CAN LOOK LIKE
------------------------------------
A CSV with the number in any column (a header row is fine), or a .txt with one number per line.
9876543210, +91 98765 43210, 919876543210 and 09876543210 are all read as the same number.
"""


def build(out: Path = DEFAULT_OUT) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    pkg = Path(__file__).resolve().parent

    def add(zf: zipfile.ZipFile, name: str, data: str, executable: bool = False) -> None:
        info = zipfile.ZipInfo(f"{FOLDER}/{name}", date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o100755 if executable else 0o100644) << 16
        zf.writestr(info, data)

    with zipfile.ZipFile(out, "w") as zf:
        for name in TOOL_FILES:
            add(zf, f"scripts/truecaller/{name}", (pkg / name).read_text(encoding="utf-8"))
        add(zf, "integrations/__init__.py", INTEGRATIONS_INIT)
        add(zf, "integrations/timeutil.py", (ROOT / "integrations" / "timeutil.py").read_text(encoding="utf-8"))
        add(zf, "requirements.txt", REQUIREMENTS)
        add(zf, "Start (Mac).command", MAC_START, executable=True)
        add(zf, "Start (Windows).bat", WINDOWS_START.replace("\n", "\r\n"))
        add(zf, "HOW TO USE.txt", HOW_TO)
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT))
