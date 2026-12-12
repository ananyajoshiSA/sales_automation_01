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
    assert "was not found" in check_against_own(["9876543210"], None, path)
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
