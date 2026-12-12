"""Local dashboard for suggesting the company name on Truecaller for the company's own numbers.

Runs on the computer whose Chrome is signed in to Truecaller (not in a cloud session): a Flask server on
127.0.0.1 serves ``dashboard.html`` and drives Chrome through ``scripts.truecaller.browser``. Every run is
checked against the own-number list (``scripts.truecaller.numbers``); a number that is not on it refuses the
whole run. Each finished or stopped run is also saved as a CSV in ``exports/truecaller/`` (times in IST).
Setup and use: docs/truecaller.md.

    python -m scripts.truecaller [--own-numbers data/truecaller/own_numbers.txt] [--port 5055] [--no-browser]
"""

from __future__ import annotations

import argparse
import csv
import random
import socket
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Protocol

from flask import Flask, Response, jsonify, request
from selenium.common.exceptions import WebDriverException

from integrations.timeutil import now_ist
from scripts.truecaller.browser import ChromeProfileManager, TruecallerAutomator, short_error
from scripts.truecaller.numbers import (
    DEFAULT_OWN_NUMBERS,
    ROOT,
    check_against_own,
    load_own_numbers,
    parse_phone_numbers,
)

HTML_PAGE_PATH = Path(__file__).resolve().parent / "dashboard.html"
REPORT_DIR = ROOT / "exports" / "truecaller"
DEFAULT_TARGET_NAME = "addictive learning technology"
DEFAULT_COUNTRY_CODE = "in"
MIN_DELAY_FLOOR = 2.0  # seconds between numbers, whatever the dashboard asks for
REPORT_COLUMNS = ["number", "prev_name", "status", "details", "time_ist"]


class Automator(Protocol):
    def is_alive(self) -> bool: ...
    def launch(self, mode: str, user_data_dir: str, profile_directory: str, remote_debug_address: str) -> None: ...
    def open_home(self) -> None: ...
    def close(self) -> None: ...
    def suggest_name_for_number(self, number: str, country_code: str, target_name: str, entity_type: str,
                                skip_if_same: bool, dry_run: bool) -> tuple[str, str, str]: ...


class TruecallerWebController:
    """Thread-safe state behind the dashboard's /api/tc/* endpoints."""

    def __init__(self, automator: Automator | None = None, own_numbers_path: Path = DEFAULT_OWN_NUMBERS,
                 report_dir: Path = REPORT_DIR, sleep: Any = time.sleep,
                 min_delay_floor: float = MIN_DELAY_FLOOR) -> None:
        self.automator = automator or TruecallerAutomator()
        self.min_delay_floor = min_delay_floor
        self.own_numbers_path = own_numbers_path
        self.report_dir = report_dir
        self._sleep = sleep
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()
        self.worker_thread: threading.Thread | None = None
        self.running = False
        self.paused = False
        self.status = "Ready"
        self.progress = 0.0
        self.attention: str | None = None
        self.rows: list[dict[str, str]] = []
        self.last_report: Path | None = None

    def _resolve_user_data_dir(self, raw_dir: str | None) -> Path:
        candidate = (raw_dir or "").strip()
        if candidate and Path(candidate).exists():
            return Path(candidate)
        return ChromeProfileManager.default_user_data_dir()

    def get_profiles(self, raw_dir: str | None) -> dict[str, Any]:
        udd = self._resolve_user_data_dir(raw_dir)
        profiles = ChromeProfileManager.discover_profiles(udd)
        return {"user_data_dir": str(udd),
                "profiles": [{"directory": p.directory, "label": p.display_label} for p in profiles]}

    def own_numbers_info(self, country_code: str = DEFAULT_COUNTRY_CODE) -> dict[str, Any]:
        own = load_own_numbers(self.own_numbers_path, country_code)
        return {"path": str(self.own_numbers_path), "found": own is not None, "count": len(own or ())}

    def save_own_numbers(self, payload: dict[str, Any]) -> tuple[bool, str | None, int]:
        """Replace the own-number list with the numbers in ``payload`` once a person has confirmed they are ours."""
        if payload.get("confirmed") is not True:
            return False, "Confirm that these are the company's own numbers before saving them.", 0
        country_code = str(payload.get("country_code") or DEFAULT_COUNTRY_CODE).strip() or DEFAULT_COUNTRY_CODE
        raw_numbers = payload.get("numbers") or []
        raw_text = "\n".join(str(x) for x in raw_numbers) if isinstance(raw_numbers, list) else str(raw_numbers)
        numbers = parse_phone_numbers(raw_text, country_code)
        if not numbers:
            return False, "There are no valid phone numbers to save.", 0
        self.own_numbers_path.parent.mkdir(parents=True, exist_ok=True)
        header = f"# Company's own calling numbers, saved from the dashboard on {now_ist():%d %b %Y %H:%M} IST\n"
        self.own_numbers_path.write_text(header + "\n".join(numbers) + "\n", encoding="utf-8")
        return True, None, len(numbers)

    def _ensure_browser(self, cfg: dict[str, Any]) -> None:
        if self.automator.is_alive():
            return
        self.automator.launch(
            mode=str(cfg.get("launch_mode") or "dedicated_profile").strip(),
            user_data_dir=str(self._resolve_user_data_dir(cfg.get("user_data_dir"))),
            profile_directory=str(cfg.get("profile_directory") or "Default").strip(),
            remote_debug_address=str(cfg.get("remote_debug_address") or "auto").strip(),
        )

    def open_truecaller(self, cfg: dict[str, Any]) -> tuple[bool, str | None]:
        try:
            self._ensure_browser(cfg)
            self.automator.open_home()
        except WebDriverException as exc:
            return False, short_error(exc)
        with self.lock:
            if not self.running:
                self.status = "Truecaller is open in Chrome. Sign in if needed, then start the run."
        return True, None

    def start_run(self, payload: dict[str, Any]) -> tuple[bool, str | None]:
        with self.lock:
            if self.running:
                return False, "A run is already in progress."
        target_name = str(payload.get("target_name") or "").strip()
        if not target_name:
            return False, "Enter the name to show in step 2."
        country_code = str(payload.get("country_code") or DEFAULT_COUNTRY_CODE).strip() or DEFAULT_COUNTRY_CODE
        raw_numbers = payload.get("numbers") or []
        raw_text = "\n".join(str(x) for x in raw_numbers) if isinstance(raw_numbers, list) else str(raw_numbers)
        numbers = parse_phone_numbers(raw_text, country_code)
        if not numbers:
            return False, "Add at least one valid phone number."
        refusal = check_against_own(numbers, load_own_numbers(self.own_numbers_path, country_code),
                                    self.own_numbers_path)
        if refusal:
            return False, refusal
        try:
            min_d = max(self.min_delay_floor, float(payload.get("min_delay", 3.0)))
            max_d = max(min_d, float(payload.get("max_delay", 6.0)))
        except (TypeError, ValueError):
            return False, "Invalid delay values."
        try:
            self._ensure_browser(payload)
        except WebDriverException as exc:
            return False, f"Could not start or connect to Chrome: {short_error(exc)}"

        with self.lock:
            self.rows.clear()
            self.running, self.paused, self.attention = True, False, None
            self.progress, self.status, self.last_report = 0.0, "Starting...", None
        self.stop_event.clear()
        self.pause_event.set()
        cfg = {
            "numbers": numbers, "country_code": country_code, "target_name": target_name,
            "entity_type": str(payload.get("entity_type") or "Auto (Business if available)"),
            "min_delay": min_d, "max_delay": max_d,
            "skip_if_same": bool(payload.get("skip_if_same", True)),
            "dry_run": bool(payload.get("dry_run", True)),
        }
        self.worker_thread = threading.Thread(target=self._worker_run, args=(cfg,), daemon=True)
        self.worker_thread.start()
        return True, None

    def _wait_while_paused(self) -> None:
        while not self.pause_event.is_set() and not self.stop_event.is_set():
            self._sleep(0.25)

    def _worker_run(self, cfg: dict[str, Any]) -> None:
        numbers: list[str] = cfg["numbers"]
        total = len(numbers)
        for idx, number in enumerate(numbers, start=1):
            self._wait_while_paused()
            if self.stop_event.is_set():
                break
            with self.lock:
                self.status = f"Processing {idx}/{total}: {number}..."
            try:
                status, prev_name, details = self.automator.suggest_name_for_number(
                    number=number, country_code=cfg["country_code"], target_name=cfg["target_name"],
                    entity_type=cfg["entity_type"], skip_if_same=cfg["skip_if_same"], dry_run=cfg["dry_run"])
            except Exception as exc:  # noqa: BLE001 - one bad page must not end the run
                status, prev_name, details = "Error", "", str(exc)
            row = {"number": number, "prev_name": prev_name, "status": status, "details": details,
                   "time_ist": now_ist().strftime("%Y-%m-%d %H:%M:%S")}
            with self.lock:
                self.rows.append(row)
                self.progress = idx / total * 100.0

            if status.startswith("Needs Attention:"):
                self.pause_event.clear()
                with self.lock:
                    self.paused, self.attention, self.status = True, details, f"Paused: {details}"
                self._wait_while_paused()

            if idx < total and not self.stop_event.is_set():
                wait_sec = random.uniform(cfg["min_delay"], cfg["max_delay"])
                with self.lock:
                    self.status = f"Waiting {wait_sec:.1f}s before the next number ({idx}/{total} done)..."
                end_wait = time.monotonic() + wait_sec
                while time.monotonic() < end_wait and not self.stop_event.is_set():
                    self._sleep(0.2)

        report = self._write_report()
        with self.lock:
            stopped = self.stop_event.is_set()
            self.running, self.paused, self.attention = False, False, None
            self.last_report = report
            done = "Stopped by user." if stopped else f"Completed {len(self.rows)} number(s)."
            self.status = done + (f" Report saved to {report}." if report else "")

    def _write_report(self) -> Path | None:
        with self.lock:
            rows = list(self.rows)
        if not rows:
            return None
        self.report_dir.mkdir(parents=True, exist_ok=True)
        path = self.report_dir / f"truecaller_suggestions_{now_ist():%Y%m%d_%H%M%S}_IST.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=REPORT_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def pause(self) -> None:
        self.pause_event.clear()
        with self.lock:
            self.paused, self.status = True, "Paused. Click Resume to continue."

    def resume(self) -> None:
        with self.lock:
            self.paused, self.attention, self.status = False, None, "Resuming..."
        self.pause_event.set()

    def stop(self) -> None:
        self.stop_event.set()
        with self.lock:
            self.paused, self.attention, self.status = False, None, "Stopping..."
        self.pause_event.set()

    def close_browser(self) -> None:
        self.stop()
        self.automator.close()
        with self.lock:
            self.status = "Browser closed."

    def state(self, since: int = 0) -> dict[str, Any]:
        with self.lock:
            return {"running": self.running, "paused": self.paused, "status": self.status,
                    "progress": self.progress, "attention": self.attention, "total_rows": len(self.rows),
                    "rows": list(self.rows[max(0, since):]),
                    "report": str(self.last_report) if self.last_report else None}


def create_flask_app(controller: TruecallerWebController | None = None) -> Flask:
    app = Flask(__name__)
    ctrl = controller or TruecallerWebController()

    @app.get("/")
    def index() -> Response:
        return Response(HTML_PAGE_PATH.read_text(encoding="utf-8"), mimetype="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-store"})

    @app.get("/api/tc/profiles")
    def api_profiles() -> Response:
        return jsonify(ctrl.get_profiles(request.args.get("user_data_dir", "")))

    @app.get("/api/tc/own-numbers")
    def api_own_numbers() -> Response:
        return jsonify(ctrl.own_numbers_info(request.args.get("country_code", DEFAULT_COUNTRY_CODE)))

    @app.post("/api/tc/own-numbers")
    def api_save_own_numbers() -> tuple[Response, int]:
        ok, err, count = ctrl.save_own_numbers(request.get_json(silent=True) or {})
        return (jsonify({"ok": True, "count": count}), 200) if ok else (jsonify({"ok": False, "error": err}), 400)

    @app.post("/api/tc/open")
    def api_open() -> tuple[Response, int]:
        ok, err = ctrl.open_truecaller(request.get_json(silent=True) or {})
        return (jsonify({"ok": True}), 200) if ok else (jsonify({"ok": False, "error": err}), 400)

    @app.post("/api/tc/start")
    def api_start() -> tuple[Response, int]:
        ok, err = ctrl.start_run(request.get_json(silent=True) or {})
        return (jsonify({"ok": True}), 200) if ok else (jsonify({"ok": False, "error": err}), 400)

    @app.post("/api/tc/pause")
    def api_pause() -> Response:
        ctrl.pause()
        return jsonify({"ok": True})

    @app.post("/api/tc/resume")
    def api_resume() -> Response:
        ctrl.resume()
        return jsonify({"ok": True})

    @app.post("/api/tc/stop")
    def api_stop() -> Response:
        ctrl.stop()
        return jsonify({"ok": True})

    @app.post("/api/tc/close-browser")
    def api_close_browser() -> Response:
        ctrl.close_browser()
        return jsonify({"ok": True})

    @app.get("/api/tc/state")
    def api_state() -> Response:
        try:
            since = int(request.args.get("since", "0"))
        except ValueError:
            since = 0
        return jsonify(ctrl.state(since))

    return app


def _pick_free_port(preferred: int = 5055) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    return preferred


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Suggest the company name on Truecaller for our own numbers.")
    parser.add_argument("--own-numbers", type=Path, default=DEFAULT_OWN_NUMBERS,
                        help="file with the company's own numbers, one per line")
    parser.add_argument("--port", type=int, default=5055, help="preferred port for the local dashboard")
    parser.add_argument("--no-browser", action="store_true", help="don't open the dashboard automatically")
    args = parser.parse_args(argv)

    controller = TruecallerWebController(own_numbers_path=args.own_numbers)
    info = controller.own_numbers_info()
    print(f"Own-number list: {info['path']} ({info['count']} numbers)" if info["found"]
          else "No company numbers saved yet: upload them in the dashboard (step 03).")
    port = _pick_free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Truecaller Name Suggester running at {url}\nPress Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    create_flask_app(controller).run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
