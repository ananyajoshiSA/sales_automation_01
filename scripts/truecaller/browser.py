"""Chrome automation for Truecaller's "Suggest name" form (Selenium). Used by ``scripts.truecaller.web``.

The browser runs as an ordinary automated Chrome: it does not hide the automation from Truecaller. When
Truecaller asks for sign-in or a verification check, ``suggest_name_for_number`` reports it and the run pauses
for a person to finish it in the Chrome window.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from selenium import webdriver
from selenium.common.exceptions import (
    SessionNotCreatedException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

TRUECALLER_HOME = "https://www.truecaller.com/"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def short_error(exc: BaseException) -> str:
    """The first useful line of a Selenium error, without chromedriver's stack trace."""
    text = getattr(exc, "msg", None) or str(exc)
    text = text.split("Stacktrace:")[0].replace("Message:", "").strip()
    return " ".join(text.split()) or exc.__class__.__name__


@dataclass
class ChromeProfile:
    """Represents a Chrome profile discovered from Local State."""

    directory: str
    name: str
    shortcut_name: str
    user_name: str

    @property
    def display_label(self) -> str:
        parts = [self.directory]
        label = self.shortcut_name or self.name
        if label:
            parts.append(label)
        if self.user_name and self.user_name not in label:
            parts.append(f"[{self.user_name}]")
        return " — ".join(parts)



class ChromeProfileManager:
    """Discovers local Chrome profiles and checks running Chrome processes."""

    @staticmethod
    def default_user_data_dir() -> Path:
        if sys.platform.startswith("win"):
            local_app_data = os.environ.get("LOCALAPPDATA", "")
            return Path(local_app_data) / "Google" / "Chrome" / "User Data"
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
        return Path.home() / ".config" / "google-chrome"

    @staticmethod
    def dedicated_user_data_dir() -> Path:
        """The tool's own Chrome folder. Its name differs from the older shared tool's, so the two never collide."""
        if sys.platform.startswith("win"):
            local_app_data = os.environ.get("LOCALAPPDATA", "")
            return Path(local_app_data) / "TruecallerSuggesterChrome"
        return Path.home() / ".truecaller_suggester_chrome"

    @staticmethod
    def profile_copy_dir() -> Path:
        """Where "Use my Chrome profile" copies the chosen profile (kept apart from the separate profile)."""
        if sys.platform.startswith("win"):
            local_app_data = os.environ.get("LOCALAPPDATA", "")
            return Path(local_app_data) / "TruecallerSuggesterProfileCopy"
        return Path.home() / ".truecaller_suggester_profile_copy"

    @staticmethod
    def release_stale_lock(user_data_dir: Path) -> None:
        """Remove the lock a crashed Chrome left in ``user_data_dir``; refuse if a live Chrome still holds it.

        Chrome writes ``SingletonLock`` as a link to ``<host>-<pid>``. A leftover lock makes the next Chrome on this
        folder exit at once, which chromedriver reports only as "Chrome instance exited".
        """
        lock = user_data_dir / "SingletonLock"
        if not (lock.is_symlink() or lock.exists()):
            return
        try:
            target = os.readlink(lock)
        except OSError:
            target = ""
        pid_text = target.rsplit("-", 1)[-1]
        if pid_text.isdigit() and _pid_alive(int(pid_text)):
            raise WebDriverException(
                "The tool's Chrome window is already open (or still closing). Quit that Chrome window "
                "(Chrome menu, Quit Google Chrome, in that window) and click the button again.")
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            try:
                (user_data_dir / name).unlink()
            except FileNotFoundError:
                pass

    @classmethod
    def discover_profiles(cls, user_data_dir: Path) -> list[ChromeProfile]:
        """Reads Chrome's Local State file to list available profiles."""
        local_state = user_data_dir / "Local State"
        if not local_state.exists():
            return []

        try:
            data = json.loads(local_state.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

        info_cache: dict[str, Any] = data.get("profile", {}).get("info_cache", {})
        profiles: list[ChromeProfile] = []
        for directory, info in info_cache.items():
            if not isinstance(info, dict):
                continue
            profiles.append(
                ChromeProfile(
                    directory=directory,
                    name=str(info.get("name", "")),
                    shortcut_name=str(info.get("shortcut_name", "")),
                    user_name=str(info.get("user_name", "")),
                )
            )

        def sort_key(p: ChromeProfile) -> tuple[int, str]:
            if p.directory == "Default":
                return (0, "")
            match = re.match(r"Profile\s+(\d+)$", p.directory)
            if match:
                return (1, f"{int(match.group(1)):05d}")
            return (2, p.directory.lower())

        profiles.sort(key=sort_key)
        return profiles

    @classmethod
    def sync_profile_to_automation_dir(cls, source_user_data_dir: Path, profile_directory: str) -> Path:
        """
        Copies Local State and the chosen Chrome profile (excluding large caches) into a
        non-default automation user-data-dir. Chrome 136+ blocks DevTools/chromedriver on
        the default User Data folder, so using a dedicated directory avoids hangs and
        lets the automation run alongside regular Chrome.
        """
        dst_root = cls.profile_copy_dir()
        dst_root.mkdir(parents=True, exist_ok=True)

        src_local_state = source_user_data_dir / "Local State"
        dst_local_state = dst_root / "Local State"
        if src_local_state.exists() and not dst_local_state.exists():
            shutil.copy2(src_local_state, dst_local_state)

        prof_name = profile_directory.strip() or "Default"
        src_prof = source_user_data_dir / prof_name
        dst_prof = dst_root / prof_name
        if src_prof.exists() and not dst_prof.exists():
            ignore = shutil.ignore_patterns(
                "Cache",
                "Code Cache",
                "GPUCache",
                "DawnCache",
                "GrShaderCache",
                "ShaderCache",
                "Service Worker",
                "OptimizationGuide*",
                "Safe Browsing*",
                "Singleton*",
                "RunningChromeVersion",
                "LOCK",
                "lockfile",
                "*.tmp",
            )
            shutil.copytree(src_prof, dst_prof, ignore=ignore, symlinks=True, dirs_exist_ok=True)
        return dst_root

    @classmethod
    def read_devtools_active_port(cls, user_data_dir: Path | None = None) -> str | None:
        """Reads 127.0.0.1:<port> from Chrome's DevToolsActivePort if remote debugging is enabled."""
        base = user_data_dir or cls.default_user_data_dir()
        port_file = base / "DevToolsActivePort"
        if not port_file.exists():
            return None
        try:
            lines = port_file.read_text(encoding="utf-8").splitlines()
            if lines and lines[0].strip().isdigit():
                return f"127.0.0.1:{lines[0].strip()}"
        except OSError:
            pass
        return None



class TruecallerAutomator:
    """Drives Chrome via Selenium to open Truecaller and suggest contact names."""

    SUGGEST_BUTTON_XPATHS = [
        "//button[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'suggest name')]",
        "//a[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'suggest name')]",
        "//*[@role='button' and contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'suggest name')]",
        "//button[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'suggest a better name')]",
    ]

    SUBMIT_WORDS = ("save", "submit", "suggest", "send", "update", "confirm", "done")

    def __init__(self) -> None:
        self.driver: webdriver.Chrome | None = None

    def is_alive(self) -> bool:
        if self.driver is None:
            return False
        try:
            _ = self.driver.current_url
            return True
        except WebDriverException:
            self.driver = None
            return False

    def launch(
        self,
        mode: str,
        user_data_dir: str,
        profile_directory: str,
        remote_debug_address: str = "auto",
    ) -> None:
        """Starts or attaches to Chrome using the requested profile configuration."""
        if self.is_alive():
            return

        options = ChromeOptions()
        if mode == "remote_debug":
            addr = remote_debug_address.strip()
            if not addr or addr.lower() == "auto":
                detected = ChromeProfileManager.read_devtools_active_port(
                    Path(user_data_dir) if user_data_dir else None
                )
                if not detected:
                    raise WebDriverException(
                        "Remote debugging is not enabled in Chrome. Open chrome://inspect/#remote-debugging "
                        "in Chrome and enable Remote Debugging, or enter a host:port address."
                    )
                addr = detected
            options.add_experimental_option("debuggerAddress", addr)
        else:
            # Chrome is left to say it is automated: nothing here hides the automation from Truecaller.
            options.add_argument("--start-maximized")

            launch_dir: Path
            if mode == "defined_profile":
                src_dir = Path(user_data_dir) if user_data_dir else ChromeProfileManager.default_user_data_dir()
                prof = profile_directory.strip() or "Default"
                # Chrome 136+ blocks chromedriver DevTools attachment on the default User Data folder.
                if src_dir.resolve() == ChromeProfileManager.default_user_data_dir().resolve():
                    launch_dir = ChromeProfileManager.sync_profile_to_automation_dir(src_dir, prof)
                else:
                    launch_dir = src_dir
                options.add_argument(f"--user-data-dir={launch_dir}")
                options.add_argument(f"--profile-directory={prof}")
            elif mode == "dedicated_profile":
                launch_dir = ChromeProfileManager.dedicated_user_data_dir()
                launch_dir.mkdir(parents=True, exist_ok=True)
                options.add_argument(f"--user-data-dir={launch_dir}")
            else:
                raise ValueError(f"Unsupported launch mode: {mode}")
            ChromeProfileManager.release_stale_lock(launch_dir)

        try:
            self.driver = webdriver.Chrome(options=options)
        except SessionNotCreatedException as exc:
            # Only "Chrome exited" / "folder in use" mean another Chrome holds the folder; any other reason (a
            # driver/Chrome version mismatch, say) is passed on as it is, shortened by short_error.
            reason = short_error(exc).lower()
            if mode == "remote_debug" or not any(k in reason for k in ("instance exited", "already in use",
                                                                         "chrome failed to start")):
                raise
            raise WebDriverException(
                "Chrome closed as soon as it opened. Usually another copy of this tool, or the Chrome window it "
                "opened, is still running. Close every Terminal window running the tool and every Chrome window it "
                "opened, then start the tool again. If it still happens, choose 'Separate profile' in step 01."
            ) from exc

    def close(self) -> None:
        if self.driver is not None:
            try:
                self.driver.quit()
            except WebDriverException:
                pass
            finally:
                self.driver = None

    def open_home(self) -> None:
        assert self.driver is not None
        self.driver.get(TRUECALLER_HOME)

    def _find_suggest_button(self) -> WebElement | None:
        assert self.driver is not None
        for xpath in self.SUGGEST_BUTTON_XPATHS:
            for elem in self.driver.find_elements(By.XPATH, xpath):
                try:
                    if elem.is_displayed() and elem.is_enabled():
                        return elem
                except StaleElementReferenceException:
                    continue
        return None

    def _detect_blocker_state(self) -> str | None:
        """Checks if Truecaller is showing a login gate, verification, or rate limit."""
        assert self.driver is not None
        current_url = (self.driver.current_url or "").lower()
        if "/auth/" in current_url or "accounts.google.com" in current_url:
            return "login_required"

        try:
            body_text = self.driver.find_element(By.TAG_NAME, "body").text.lower()
        except WebDriverException:
            return None

        if any(
            phrase in body_text
            for phrase in (
                "sign in to unlock",
                "sign in to view",
                "sign in with google",
                "sign in with microsoft",
                "log in to continue",
                "create an account to continue",
                "get the caller’s name in the truecaller app",
                "get the caller's name in the truecaller app",
            )
        ) and self._find_suggest_button() is None:
            return "login_required"

        if any(
            phrase in body_text
            for phrase in (
                "verify you are human",
                "complete the captcha",
                "are you a robot",
                "unusual traffic",
                "too many requests",
                "rate limit",
            )
        ):
            return "verification_or_limit"

        return None

    @staticmethod
    def _is_valid_caller_name(text: str) -> bool:
        """Filters out button labels, avatar initials, phone numbers, and page boilerplate."""
        cleaned = " ".join(text.split()).strip()
        if not cleaned or len(cleaned) > 120:
            return False
        low = cleaned.lower()
        ignored = {
            "truecaller",
            "save contact",
            "suggest name",
            "suggest a better name",
            "mark as spam",
            "download",
            "address",
            "unknown",
        }
        if low in ignored or "truecaller" in low or "identify unknown" in low:
            return False
        # Skip single-letter avatar badges or pure phone numbers/punctuation.
        if len(cleaned) <= 1 or not any(ch.isalpha() for ch in cleaned):
            return False
        return True

    def _extract_current_name(self, suggest_btn: WebElement | None = None) -> str:
        """Best-effort extraction of the caller name displayed before Suggest name."""
        assert self.driver is not None
        btn = suggest_btn or self._find_suggest_button()
        if btn is not None:
            try:
                candidates = self.driver.execute_script(
                    """
                    const btn = arguments[0];
                    const btnRect = btn.getBoundingClientRect();
                    let card = btn.parentElement;
                    for (let i = 0; i < 6 && card && card.parentElement; i++) {
                        if (card.innerText && card.innerText.length > 30 && card.innerText.length < 1500) {
                            const txt = card.innerText.toLowerCase();
                            if (txt.includes('save contact') || txt.includes('mark as spam')) break;
                        }
                        card = card.parentElement;
                    }
                    if (!card) return [];

                    const out = [];
                    const named = card.querySelectorAll('h1, h2, h3, [data-testid*="name" i], [class*="name" i]');
                    for (const el of named) {
                        const t = (el.innerText || '').trim();
                        if (t) out.push(t);
                    }

                    // Also inspect visible text blocks positioned directly above the Suggest name button.
                    const above = [];
                    const els = card.querySelectorAll('h1, h2, h3, h4, p, span, div');
                    for (const el of els) {
                        if (el.children.length > 0) continue;
                        const t = (el.innerText || '').trim();
                        if (!t) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width === 0 || r.height === 0) continue;
                        if (r.bottom <= btnRect.top + 8 && r.top >= 0) {
                            const fs = parseFloat(getComputedStyle(el).fontSize || '14');
                            above.push({ t, dy: btnRect.top - r.bottom, fs });
                        }
                    }
                    above.sort((a, b) => (b.fs - a.fs) || (a.dy - b.dy));
                    for (const item of above) out.push(item.t);
                    return out;
                    """,
                    btn,
                )
                if isinstance(candidates, list):
                    for raw in candidates:
                        if isinstance(raw, str) and self._is_valid_caller_name(raw):
                            return " ".join(raw.split()).strip()
            except WebDriverException:
                pass

        for css in ("main h1", "h1", "[data-testid*='name' i]", "main h2"):
            for elem in self.driver.find_elements(By.CSS_SELECTOR, css):
                try:
                    text = elem.text.strip()
                except StaleElementReferenceException:
                    continue
                if self._is_valid_caller_name(text):
                    return " ".join(text.split()).strip()
        return ""

    def _safe_click(self, element: WebElement) -> None:
        assert self.driver is not None
        self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
        time.sleep(0.15)
        try:
            element.click()
        except WebDriverException:
            self.driver.execute_script("arguments[0].click();", element)

    def _find_modal_container(self, timeout: float = 8.0) -> WebElement | None:
        """Waits for the Suggest Name modal or inline form container to appear."""
        assert self.driver is not None
        deadline = time.time() + timeout
        while time.time() < deadline:
            candidates = self.driver.find_elements(
                By.CSS_SELECTOR,
                "[role='dialog'], [aria-modal='true'], div[class*='modal' i], div[class*='dialog' i], form",
            )
            for container in reversed(candidates):
                try:
                    if not container.is_displayed():
                        continue
                    inputs = self._visible_text_inputs(container)
                    if inputs:
                        return container
                except StaleElementReferenceException:
                    continue
            time.sleep(0.25)
        return None

    @staticmethod
    def _visible_text_inputs(container: WebElement) -> list[WebElement]:
        """Finds visible, enabled text inputs inside a container (excluding search bar)."""
        found: list[WebElement] = []
        for elem in container.find_elements(By.CSS_SELECTOR, "input, textarea"):
            try:
                if not (elem.is_displayed() and elem.is_enabled()):
                    continue
                input_type = (elem.get_attribute("type") or "text").lower()
                if input_type in {"hidden", "radio", "checkbox", "submit", "button", "reset", "file"}:
                    continue
                placeholder = (elem.get_attribute("placeholder") or "").lower()
                aria = (elem.get_attribute("aria-label") or "").lower()
                if "search" in placeholder or "phone" in placeholder or "search" in aria:
                    continue
                found.append(elem)
            except StaleElementReferenceException:
                continue
        return found

    def _maybe_select_entity_type(self, modal: WebElement, entity_type: str) -> None:
        """Selects Business or Person option inside the modal if present."""
        if entity_type not in {"Business", "Person", "Auto (Business if available)"}:
            return
        want = "business" if "Business" in entity_type else "person"
        xpath = (
            ".//*[(self::button or self::label or @role='radio' or @role='tab' or self::span or self::div)"
            f" and contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{want}')]"
        )
        for elem in modal.find_elements(By.XPATH, xpath):
            try:
                text = elem.text.strip()
                if elem.is_displayed() and text and len(text) <= 30:
                    self._safe_click(elem)
                    time.sleep(0.35)
                    return
            except (StaleElementReferenceException, WebDriverException):
                continue

    def _set_input_value(self, elem: WebElement, value: str) -> None:
        """Reliably fills both plain HTML inputs and React-controlled inputs."""
        assert self.driver is not None
        self._safe_click(elem)
        try:
            self.driver.execute_script("if (arguments[0].select) arguments[0].select();", elem)
        except WebDriverException:
            pass
        select_all_mod = Keys.COMMAND if sys.platform == "darwin" else Keys.CONTROL
        elem.send_keys(select_all_mod, "a")
        elem.send_keys(Keys.BACKSPACE)
        elem.clear()
        elem.send_keys(value)

        current = elem.get_attribute("value") or ""
        if current != value:
            self.driver.execute_script(
                """
                const el = arguments[0];
                const val = arguments[1];
                const proto = el.tagName === 'TEXTAREA'
                    ? window.HTMLTextAreaElement.prototype
                    : window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (setter) {
                    setter.call(el, val);
                } else {
                    el.value = val;
                }
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                """,
                elem,
                value,
            )

    def _find_submit_button(self, modal: WebElement) -> WebElement | None:
        buttons = modal.find_elements(By.CSS_SELECTOR, "button, [role='button'], input[type='submit']")
        fallback_submit: WebElement | None = None
        for btn in buttons:
            try:
                if not (btn.is_displayed() and btn.is_enabled()):
                    continue
                label = (btn.text or btn.get_attribute("value") or btn.get_attribute("aria-label") or "").strip().lower()
                if any(bad in label for bad in ("cancel", "close", "dismiss", "back")):
                    continue
                if any(word in label for word in self.SUBMIT_WORDS):
                    return btn
                if (btn.get_attribute("type") or "").lower() == "submit":
                    fallback_submit = btn
            except StaleElementReferenceException:
                continue
        return fallback_submit

    def suggest_name_for_number(
        self,
        number: str,
        country_code: str,
        target_name: str,
        entity_type: str,
        skip_if_same: bool,
        dry_run: bool,
    ) -> tuple[str, str, str]:
        """
        Navigates to https://www.truecaller.com/search/<country_code>/<number> and submits
        the suggested name.

        Returns: (status, previous_name, details)
        Possible statuses:
          - "Updated"
          - "Dry Run"
          - "Skipped (Already Matches)"
          - "Not Found / No Suggest Button"
          - "Needs Attention: <reason>" (caller should pause for user)
          - "Error"
        """
        assert self.driver is not None
        url = f"https://www.truecaller.com/search/{country_code.strip().lower()}/{number}"
        self.driver.get(url)

        # Wait for page to render either Suggest button or a blocker/not-found state.
        deadline = time.time() + 15.0
        suggest_btn: WebElement | None = None
        while time.time() < deadline:
            blocker = self._detect_blocker_state()
            if blocker == "login_required":
                return ("Needs Attention: Login Required", "", "Sign in to Truecaller in Chrome, then click Resume.")
            if blocker == "verification_or_limit":
                return (
                    "Needs Attention: Verification / Rate Limit",
                    "",
                    "Resolve verification or wait in Chrome, then click Resume.",
                )

            suggest_btn = self._find_suggest_button()
            if suggest_btn is not None:
                break

            try:
                body = self.driver.find_element(By.TAG_NAME, "body").text.lower()
                if any(msg in body for msg in ("no result", "not found", "couldn't find", "invalid number")):
                    return ("Not Found / No Suggest Button", "", f"No profile result at {url}")
            except WebDriverException:
                pass
            time.sleep(0.35)

        if suggest_btn is None:
            return ("Not Found / No Suggest Button", "", "Timed out waiting for 'Suggest name' button.")

        prev_name = self._extract_current_name(suggest_btn)
        if skip_if_same and prev_name and prev_name.strip().lower() == target_name.strip().lower():
            return ("Skipped (Already Matches)", prev_name, f"Current name is already '{prev_name}'.")

        self._safe_click(suggest_btn)

        modal = self._find_modal_container(timeout=8.0)
        if modal is None:
            blocker = self._detect_blocker_state()
            if blocker == "login_required":
                return ("Needs Attention: Login Required", prev_name, "Clicking 'Suggest name' triggered login.")
            return ("Error", prev_name, "Clicked 'Suggest name' but no input modal was detected.")

        self._maybe_select_entity_type(modal, entity_type)
        inputs = self._visible_text_inputs(modal)
        if not inputs:
            return ("Error", prev_name, "Modal opened, but no editable name input was found.")

        if len(inputs) == 1:
            self._set_input_value(inputs[0], target_name)
        else:
            # If First Name + Last Name fields appear, split on the first space unless first field asks for full/business name.
            first_hint = (
                (inputs[0].get_attribute("placeholder") or "") + " " + (inputs[0].get_attribute("name") or "")
            ).lower()
            if "business" in first_hint or "company" in first_hint or "full" in first_hint:
                self._set_input_value(inputs[0], target_name)
            else:
                parts = target_name.strip().split(" ", 1)
                self._set_input_value(inputs[0], parts[0])
                if len(parts) > 1:
                    self._set_input_value(inputs[1], parts[1])

        submit_btn = self._find_submit_button(modal)
        if submit_btn is None:
            return ("Error", prev_name, "Filled name, but could not locate the Save/Submit button.")

        was_suffix = f" (was '{prev_name}')" if prev_name else ""
        if dry_run:
            try:
                self.driver.execute_script(
                    "arguments[0].style.outline='3px solid #22c55e'; arguments[0].style.outlineOffset='2px';",
                    submit_btn,
                )
            except WebDriverException:
                pass
            return ("Dry Run", prev_name, f"Filled '{target_name}'{was_suffix} (Submit button highlighted, not clicked).")

        self._safe_click(submit_btn)

        # Wait briefly for modal to close or feedback to appear.
        try:
            WebDriverWait(self.driver, 6.0).until(EC.staleness_of(submit_btn))
            return ("Updated", prev_name, f"Suggested '{target_name}'{was_suffix} successfully.")
        except TimeoutException:
            # Modal might stay open briefly or show an inline error/confirmation.
            try:
                modal_text = modal.text.lower()
                if any(ok in modal_text for ok in ("thank", "submitted", "suggested", "saved", "updated")):
                    return ("Updated", prev_name, f"Suggested '{target_name}'{was_suffix} (confirmation shown).")
            except (StaleElementReferenceException, WebDriverException):
                return ("Updated", prev_name, f"Suggested '{target_name}'{was_suffix} successfully.")
            return ("Updated (Unconfirmed)", prev_name, f"Clicked Submit{was_suffix}; verify result in Chrome if needed.")


