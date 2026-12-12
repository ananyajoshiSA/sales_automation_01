from __future__ import annotations

import csv
from pathlib import Path

import pytest

pytest.importorskip("flask")
pytest.importorskip("selenium")

from scripts.truecaller.web import TruecallerWebController, create_flask_app  # noqa: E402


class FakeAutomator:
    def __init__(self, results: dict[str, tuple[str, str, str]] | None = None) -> None:
        self.results = results or {}
        self.calls: list[tuple[str, bool]] = []
        self.alive = False

    def is_alive(self) -> bool:
        return self.alive

    def launch(self, **kwargs) -> None:
        self.alive = True

    def open_home(self) -> None:
        pass

    def close(self) -> None:
        self.alive = False

    def suggest_name_for_number(self, number, country_code, target_name, entity_type, skip_if_same, dry_run):
        self.calls.append((number, dry_run))
        return self.results.get(number, ("Dry Run" if dry_run else "Updated", "Old Name", "ok"))


def _controller(tmp_path, automator, own="9876543210\n9123456780\n"):
    own_path = tmp_path / "own_numbers.txt"
    own_path.write_text(own, encoding="utf-8")
    return TruecallerWebController(automator=automator, own_numbers_path=own_path, report_dir=tmp_path / "out",
                                   sleep=lambda s: None, min_delay_floor=0)


def _run(ctrl, payload):
    ok, err = ctrl.start_run(payload)
    assert ok, err
    ctrl.worker_thread.join(timeout=5)
    assert not ctrl.worker_thread.is_alive()


def test_run_with_a_number_outside_the_list_is_refused_before_chrome_is_touched(tmp_path):
    auto = FakeAutomator()
    ctrl = _controller(tmp_path, auto)
    ok, err = ctrl.start_run({"target_name": "addictive learning technology",
                              "numbers": ["9876543210", "+91 90000 00001"]})
    assert not ok and "9000000001" in err
    assert auto.calls == [] and not auto.alive


def test_run_defaults_to_test_run_and_saves_an_ist_report(tmp_path):
    auto = FakeAutomator()
    ctrl = _controller(tmp_path, auto)
    _run(ctrl, {"target_name": "addictive learning technology", "numbers": ["+919876543210", "09123456780"],
                "min_delay": 0, "max_delay": 0})
    assert auto.calls == [("9876543210", True), ("9123456780", True)]
    state = ctrl.state()
    assert [r["status"] for r in state["rows"]] == ["Dry Run", "Dry Run"]
    report = Path(state["report"])
    assert report.parent == tmp_path / "out" and report.name.endswith("_IST.csv")
    with report.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["number"] for r in rows] == ["9876543210", "9123456780"]
    assert set(rows[0]) == {"number", "prev_name", "status", "details", "time_ist"}


def test_verification_pauses_the_run_until_a_person_resumes(tmp_path):
    auto = FakeAutomator({"9876543210": ("Needs Attention: Verification / Rate Limit", "", "Resolve it in Chrome")})
    ctrl = _controller(tmp_path, auto)
    ok, _ = ctrl.start_run({"target_name": "x", "numbers": ["9876543210", "9123456780"], "dry_run": False,
                            "min_delay": 0, "max_delay": 0})
    assert ok
    for _ in range(200):
        if ctrl.state()["attention"]:
            break
        ctrl.worker_thread.join(timeout=0.01)
    assert ctrl.state()["attention"] == "Resolve it in Chrome" and len(auto.calls) == 1
    ctrl.resume()
    ctrl.worker_thread.join(timeout=5)
    assert [c[0] for c in auto.calls] == ["9876543210", "9123456780"]
    assert ctrl.state()["rows"][1]["status"] == "Updated"


def test_api_refuses_outside_numbers_and_reports_the_list(tmp_path):
    ctrl = _controller(tmp_path, FakeAutomator())
    client = create_flask_app(ctrl).test_client()
    info = client.get("/api/tc/own-numbers").get_json()
    assert info["found"] and info["count"] == 2
    resp = client.post("/api/tc/start", json={"target_name": "x", "numbers": ["9000000001"]})
    assert resp.status_code == 400 and "not on our own-number list" in resp.get_json()["error"]
    assert client.get("/").status_code == 200


def test_company_numbers_saved_from_the_dashboard_need_confirmation_then_unlock_the_run(tmp_path):
    auto = FakeAutomator()
    ctrl = TruecallerWebController(automator=auto, own_numbers_path=tmp_path / "data" / "own_numbers.txt",
                                   report_dir=tmp_path / "out", sleep=lambda s: None, min_delay_floor=0)
    client = create_flask_app(ctrl).test_client()
    assert client.get("/api/tc/own-numbers").get_json()["found"] is False
    ok, err = ctrl.start_run({"target_name": "x", "numbers": ["9876543210"]})
    assert not ok and "no list of our own numbers yet" in err

    resp = client.post("/api/tc/own-numbers", json={"numbers": ["+91 98765 43210", "09123456780"]})
    assert resp.status_code == 400 and "Confirm" in resp.get_json()["error"]
    resp = client.post("/api/tc/own-numbers", json={"numbers": ["+91 98765 43210", "09123456780"], "confirmed": True})
    assert resp.get_json() == {"ok": True, "count": 2}
    assert client.get("/api/tc/own-numbers").get_json()["count"] == 2

    _run(ctrl, {"target_name": "x", "numbers": ["9876543210"], "min_delay": 0, "max_delay": 0})
    assert auto.calls == [("9876543210", True)]
