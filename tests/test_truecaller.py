from __future__ import annotations

from pathlib import Path

from scripts.truecaller.numbers import check_against_own, load_own_numbers, parse_phone_numbers

PKG = Path(__file__).resolve().parents[1] / "scripts" / "truecaller"


def test_parse_strips_indian_prefixes_formatting_comments_and_duplicates():
    raw = "+91 98765 43210\n919876543210\n09123456780\n# a comment\n\n(912) 345-6780\n9123456780\n"
    assert parse_phone_numbers(raw, "in") == ["9876543210", "9123456780"]
    assert parse_phone_numbers("+1 415 555 0100", "us") == ["14155550100"]


def test_own_number_list_missing_empty_outside_and_all_inside(tmp_path):
    path = tmp_path / "own_numbers.txt"
    assert load_own_numbers(path) is None
    assert "no list of our own numbers yet" in check_against_own(["9876543210"], None, path)
    path.write_text("# company numbers\n", encoding="utf-8")
    assert "is empty" in check_against_own(["9876543210"], load_own_numbers(path), path)
    path.write_text("+91 98765 43210\n9123456780\n", encoding="utf-8")
    own = load_own_numbers(path)
    assert check_against_own(["9876543210", "9123456780"], own, path) is None
    refusal = check_against_own(["9876543210", "9000000001"], own, path)
    assert refusal.startswith("1 of 2 numbers are not on our own-number list") and "9000000001" in refusal


def test_browser_does_not_hide_the_automation():
    """The uploaded tool masked navigator.webdriver and Chrome's automation flags; this copy must not."""
    src = (PKG / "browser.py").read_text(encoding="utf-8")
    for masked in ("navigator, 'webdriver'", "AutomationControlled", "excludeSwitches", "useAutomationExtension",
                   "addScriptToEvaluateOnNewDocument"):
        assert masked not in src


def test_dashboard_starts_in_test_run_and_reports_ist():
    page = (PKG / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="dry" checked' in page
    assert '"time_ist"' in page and "timestamp" not in page


def test_bundle_is_a_self_contained_folder_with_start_files(tmp_path):
    import subprocess
    import sys
    import zipfile

    from scripts.truecaller.bundle import FOLDER, build

    out = build(tmp_path / "bundle.zip")
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        mac = zf.getinfo(f"{FOLDER}/Start (Mac).command")
        zf.extractall(tmp_path / "x")
    for name in ("scripts/truecaller/web.py", "scripts/truecaller/dashboard.html", "integrations/timeutil.py",
                 "requirements.txt", "Start (Windows).bat", "HOW TO USE.txt"):
        assert f"{FOLDER}/{name}" in names
    assert f"{FOLDER}/scripts/truecaller/bundle.py" not in names
    assert (mac.external_attr >> 16) & 0o111  # executable, so a double-click runs it
    root = tmp_path / "x" / FOLDER
    probe = ("from scripts.truecaller.numbers import ROOT, DEFAULT_OWN_NUMBERS; import integrations.timeutil; "
             "print(ROOT); print(DEFAULT_OWN_NUMBERS)")
    lines = subprocess.run([sys.executable, "-c", probe], cwd=root, capture_output=True, text=True,
                           check=True).stdout.splitlines()
    assert Path(lines[0]) == root.resolve()
    assert Path(lines[1]) == root.resolve() / "data" / "truecaller" / "own_numbers.txt"


def test_dashboard_csv_upload_reads_numbers_written_with_spaces():
    """'+91 98765 43210' has no 7 digits in a row; the upload must count digits, not look for a run of them."""
    page = (PKG / "dashboard.html").read_text(encoding="utf-8")
    assert 'replace(/\\D/g, "").length >= 7' in page and "/\\d{7,}/.test" not in page


def test_dashboard_defaults_to_the_separate_chrome_profile():
    page = (PKG / "dashboard.html").read_text(encoding="utf-8")
    assert 'value="dedicated_profile" checked' in page and 'value="defined_profile" checked' not in page


def test_country_written_as_india_still_searches_truecaller_india():
    """A run with the country box set to "india" searched /search/india/918064272120 and found nothing."""
    from scripts.truecaller.numbers import normalize_country

    for written in ("in", "IN", "India", " india ", "IND", "+91", "91", ""):
        assert normalize_country(written) == "in"
    assert parse_phone_numbers("+918064272120\n918064272132", "india") == ["8064272120", "8064272132"]
    assert normalize_country("us") == "us"
