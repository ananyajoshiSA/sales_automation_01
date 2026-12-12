"""Phone-number cleaning and the own-number allowlist for the Truecaller name suggester.

The suggester only ever submits a name for numbers the company owns and calls from. The list of those
numbers lives in a plain text file, one number per line (default ``data/truecaller/own_numbers.txt``,
git-ignored like the rest of ``data/``). A run with any number that is not on that list is refused whole.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OWN_NUMBERS = ROOT / "data" / "truecaller" / "own_numbers.txt"


_COUNTRY_ALIASES = {"in": "in", "ind": "in", "india": "in", "91": "in", "+91": "in"}


def normalize_country(country_code: str | None) -> str:
    """Truecaller's two-letter country in its search address ("in"); "India", "IND", "+91" and "91" all mean "in"."""
    raw = (country_code or "").strip().lower()
    return _COUNTRY_ALIASES.get(raw, raw) or "in"


def parse_phone_numbers(raw_text: str, country_code: str = "in") -> list[str]:
    """Line-wise numbers, formatting stripped, blanks and ``#`` comments skipped, duplicates dropped.

    For India (``in``) a ``+91``, ``91`` or leading ``0`` prefix is removed, leaving 10 digits.
    """
    cleaned: list[str] = []
    seen: set[str] = set()
    cc = normalize_country(country_code)
    for line in raw_text.splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        digits = re.sub(r"[^\d+]", "", token)
        if not digits:
            continue
        if cc == "in":
            if digits.startswith("+91") and len(digits) == 13:
                digits = digits[3:]
            elif digits.startswith("91") and len(digits) == 12:
                digits = digits[2:]
            elif digits.startswith("0") and len(digits) == 11:
                digits = digits[1:]
        else:
            digits = digits.lstrip("+")
        if digits and digits not in seen:
            seen.add(digits)
            cleaned.append(digits)
    return cleaned


def load_own_numbers(path: Path, country_code: str = "in") -> set[str] | None:
    """The company's own numbers from ``path``; None when the file does not exist."""
    if not path.exists():
        return None
    return set(parse_phone_numbers(path.read_text(encoding="utf-8"), country_code))


def check_against_own(numbers: list[str], own: set[str] | None, path: Path) -> str | None:
    """None when every number is on the own-number list, else the message that refuses the run."""
    if own is None:
        return ("There is no list of our own numbers yet. Upload your company numbers file in step 03 and click "
                f"'Save as our company numbers' (it is kept at {path}).")
    if not own:
        return ("The list of our own numbers is empty. Upload your company numbers file in step 03 and click "
                f"'Save as our company numbers' (it is kept at {path}).")
    outside = [n for n in numbers if n not in own]
    if not outside:
        return None
    shown = ", ".join(outside[:10]) + (f" and {len(outside) - 10} more" if len(outside) > 10 else "")
    return (f"{len(outside)} of {len(numbers)} numbers are not on our own-number list ({path}): {shown}. "
            "The tool only suggests names for numbers the company owns. Remove them from the run, or add them "
            "to the list if they really are company numbers.")
