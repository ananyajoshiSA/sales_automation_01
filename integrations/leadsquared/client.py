"""LeadSquared REST API client.

Docs: https://apidocs.leadsquared.com/
Auth is via ``accessKey`` / ``secretKey`` query parameters on every request.
Credentials are read from the environment, never hard-coded:

    LEADSQUARED_HOST        e.g. api-in21.leadsquared.com or https://api-in21.leadsquared.com/v2/
    LEADSQUARED_ACCESS_KEY
    LEADSQUARED_SECRET_KEY

Every HTTP attempt (retries included) first takes a slot from the shared admission gate
(``admission.py``): at most two attempts at once per LeadSquared account across the Python processes on this
machine, a cooldown after each (default 0.5 s), at most 10 starts in any 5 s, optional request and record budgets,
and Retry-After holds.
It limits this integration's demand on LeadSquared; it doesn't cut the number of requests a job needs.
Settings and limits: docs/leadsquared_load_control.md.
"""

from __future__ import annotations

import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterable, Iterator, Mapping

import requests

from integrations.leadsquared import admission as _admission
from integrations.leadsquared.admission import (
    AdmissionDeferred as _Deferred, CoordinatorUnavailable as _Unavailable, endpoint_category, requested_records,
)
from integrations.timeutil import EDIT_MARGIN, now_utc, utc

DEFAULT_HOST = "https://api-in21.leadsquared.com/v2/"


def normalize_host(host: str) -> str:
    """``https://<host>/v2/`` from a bare host (``api-in21.leadsquared.com``) or a full base URL."""
    host = host.strip().rstrip("/")
    if "://" not in host:
        host = "https://" + host
    if not host.endswith("/v2"):
        host += "/v2"
    return host + "/"


class LeadSquaredError(Exception):
    """Raised when the API returns an error or an unexpected response."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class AdmissionDeferred(LeadSquaredError):
    """Nothing was sent: a request budget is used up, or the wait for a slot would be too long.

    ``next_eligible`` (UTC datetime, or None if no time is known) says when to try again; ``reason`` says why.
    Jobs should stop, keep their checkpoint and report the deferral, not record the work as done.
    """

    def __init__(self, message: str, reason: str = "", next_eligible: datetime | None = None):
        super().__init__(message)
        self.reason = reason
        self.next_eligible = next_eligible


class CoordinatorUnavailable(LeadSquaredError):
    """The shared admission store can't be used, so nothing was sent (there is no unpaced fallback)."""


def to_attributes(fields: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Convert ``{"FirstName": "A"}`` into LeadSquared's ``[{"Attribute":..., "Value":...}]`` form."""
    return [{"Attribute": k, "Value": "" if v is None else v} for k, v in fields.items()]


def parse_activity_note(note: str | None) -> dict[str, str]:
    """Split LeadSquared's ``Key{=}Value{next}...`` activity note into a dict.

    Repeated keys keep the last non-empty value.
    """
    out: dict[str, str] = {}
    for part in (note or "").split("{next}"):
        if "{=}" not in part:
            continue
        key, _, value = part.partition("{=}")
        if value or key not in out:
            out[key] = value
    return out


PHONE_INBOUND = 21
PHONE_OUTBOUND = 22


def parse_phone_call(activity: dict) -> dict[str, Any]:
    """Flatten an inbound/outbound phone call activity into one record.

    ``start_utc`` is the call start in UTC (``CreatedOn``); ``modified_utc`` is the last edit, which is what
    the activity API filters on. ``status`` is e.g. Answered / NotAnswered / CallFailure (outbound) or
    Answered / Missed (inbound). The note's ``StartTime`` fields are not used: one is UTC, the other IST,
    and neither says which (``integrations/timeutil.py``).
    """
    import json as _json

    note = parse_activity_note(activity.get("ActivityEvent_Note"))
    src: dict = {}
    if note.get("SourceData"):
        try:
            src = _json.loads(note["SourceData"])
        except ValueError:
            src = {}
    try:
        duration = int(float(note.get("Duration") or 0))
    except ValueError:
        duration = 0
    event = int(activity.get("ActivityEvent") or 0)
    return {
        "activity_id": activity.get("ProspectActivityId") or activity.get("Id"),
        "lead_id": activity.get("RelatedProspectId"),
        "direction": "inbound" if event == PHONE_INBOUND else "outbound",
        "start_utc": activity.get("CreatedOn"),
        "modified_utc": activity.get("ModifiedOn"),
        "user_id": note.get("UserId") or activity.get("Owner") or activity.get("CreatedBy"),
        "caller": note.get("Caller") or activity.get("CreatedByName"),
        "status": note.get("Status") or activity.get("Status"),
        "duration": duration,
        "call_notes": note.get("CallNotes"),
        "recording_url": note.get("ResourceURL"),
        "lead_number": src.get("DestinationNumber") if event == PHONE_OUTBOUND else src.get("SourceNumber"),
        "display_number": note.get("DisplayNumber"),
    }


def format_datetime(dt: datetime) -> str:
    """LeadSquared expects UTC timestamps as ``YYYY-MM-DD HH:MM:SS``."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def retry_after_seconds(value: str | None, now_wall: Callable[[], float] = time.time) -> float | None:
    """Seconds to wait from a ``Retry-After`` header (whole seconds or an HTTP date); None if missing or malformed."""
    value = (value or "").strip()
    if value.isascii() and value.isdigit():
        return float(value)
    if not value:
        return None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max(0.0, when.timestamp() - now_wall())


def _status_class(code: int) -> str:
    return "429" if code == 429 else f"{code // 100}xx"


def _is_api_error(resp: requests.Response) -> bool:
    try:
        body = resp.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("Status") == "Error"


class LeadSquaredClient:
    def __init__(
        self,
        access_key: str | None = None,
        secret_key: str | None = None,
        host: str | None = None,
        timeout: float = 30,
        max_retries: int = 3,
        session: requests.Session | None = None,
    ):
        self.access_key = access_key or os.environ.get("LEADSQUARED_ACCESS_KEY")
        self.secret_key = secret_key or os.environ.get("LEADSQUARED_SECRET_KEY")
        if not self.access_key or not self.secret_key:
            raise LeadSquaredError(
                "Missing credentials: set LEADSQUARED_ACCESS_KEY and LEADSQUARED_SECRET_KEY"
            )
        host = host or os.environ.get("LEADSQUARED_HOST") or DEFAULT_HOST
        self.host = normalize_host(host)
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        try:
            # One gate per account, made once per process and shared by every client; never reset here.
            self.admission = _admission.shared_admission(self.host, self.access_key)
        except _admission.CoordinatorUnavailable as exc:
            raise CoordinatorUnavailable(str(exc)) from exc
        self.max_ids_per_bulk = self.admission.config.max_ids_per_bulk

    # ------------------------------------------------------------------ core

    def request(
        self,
        method: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        query = {"accessKey": self.access_key, "secretKey": self.secret_key}
        if params:
            query.update({k: v for k, v in params.items() if v is not None})
        url = self.host + path.lstrip("/")

        lead_ids = (json.get("SearchParameters") or {}).get("LeadIds") \
            if isinstance(json, dict) and isinstance(json.get("SearchParameters"), dict) else None
        if isinstance(lead_ids, list) and len(lead_ids) > self.max_ids_per_bulk:
            raise ValueError(f"{len(lead_ids)} lead IDs in one request; send at most {self.max_ids_per_bulk} "
                             "(LEADSQUARED_MAX_IDS_PER_BULK_REQUEST) per request")
        category, records = endpoint_category(path), requested_records(json)
        gate, clock = self.admission, _admission.wall_clock
        retry_at = -math.inf  # a retry's own earliest start (wall clock); the gate's deadline may be later
        for attempt in range(self.max_retries + 1):
            failure = None
            # The slot covers only the HTTP attempt: the body is read inside session.request (no streaming),
            # and parsing and retry waits happen outside it.
            try:
                with gate.slot(category, records, retry_at) as outcome:
                    try:
                        resp = self.session.request(
                            method, url, params=query, json=json, timeout=self.timeout
                        )
                    except requests.RequestException as exc:
                        failure = exc
                        outcome["status"] = "network error"
                    else:
                        outcome["status"] = _status_class(resp.status_code)
                        wait = retry_after_seconds(resp.headers.get("Retry-After"), clock)
                        if resp.status_code == 429 and wait is not None:
                            # Set before the slot is freed, so no other caller starts before LeadSquared allows.
                            gate.hold_until(clock() + wait)
            except _Deferred as exc:
                raise AdmissionDeferred(str(exc), exc.reason, exc.next_eligible) from exc
            except _Unavailable as exc:
                raise CoordinatorUnavailable(str(exc)) from exc
            if failure is not None:
                if attempt < self.max_retries:
                    retry_at = clock() + 2**attempt
                    continue
                # requests puts the full URL, keys included, in its message: strip them and drop the chained
                # exception so neither a log nor a traceback shows them.
                text = str(failure).replace(self.access_key, "***").replace(self.secret_key, "***")
                raise LeadSquaredError(f"{method} {path} failed: {text}") from None

            # 429 = rate limited, 5xx = transient server error. LeadSquared also uses
            # 500 for validation errors (JSON body with Status=Error) — don't retry those.
            if (resp.status_code == 429 or (resp.status_code >= 500 and not _is_api_error(resp))) \
                    and attempt < self.max_retries:
                retry_at = clock() + (2**attempt if wait is None else wait)
                continue
            break

        try:
            data = resp.json() if resp.content else None
        except ValueError:
            data = resp.text

        if not resp.ok or (isinstance(data, dict) and data.get("Status") == "Error"):
            message = data.get("ExceptionMessage") if isinstance(data, dict) else None
            raise LeadSquaredError(
                f"{method} {path} -> HTTP {resp.status_code}: {message or data}",
                status_code=resp.status_code,
                payload=data,
            )
        return data

    # ----------------------------------------------------------------- leads

    def get_lead_metadata(self) -> list[dict]:
        """All lead fields (standard + custom ``mx_*``) with their schema names and types."""
        return self.request("GET", "LeadManagement.svc/LeadsMetaData.Get")

    def get_lead_by_id(self, lead_id: str) -> dict | None:
        data = self.request("GET", "LeadManagement.svc/Leads.GetById", params={"id": lead_id})
        return data[0] if data else None

    def get_lead_by_email(self, email: str) -> dict | None:
        data = self.request(
            "GET", "LeadManagement.svc/Leads.GetByEmailaddress", params={"emailaddress": email}
        )
        return data[0] if data else None

    def get_lead_by_phone(self, phone: str) -> list[dict]:
        return self.request(
            "GET", "LeadManagement.svc/RetrieveLeadByPhoneNumber", params={"phone": phone}
        ) or []

    def search_leads(
        self,
        lookup_name: str,
        lookup_value: str,
        operator: str = "=",
        columns: Iterable[str] | None = None,
        page_index: int = 1,
        page_size: int = 100,
        sort_by: str = "ModifiedOn",
        descending: bool = True,
    ) -> list[dict]:
        """Search leads by a single field, e.g. ``search_leads("mx_City", "Delhi")``."""
        body: dict[str, Any] = {
            "Parameter": {
                "LookupName": lookup_name,
                "LookupValue": lookup_value,
                "SqlOperator": operator,
            },
            "Paging": {"PageIndex": page_index, "PageSize": page_size},
            "Sorting": {"ColumnName": sort_by, "Direction": "1" if descending else "0"},
        }
        if columns:
            body["Columns"] = {"Include_CSV": ",".join(columns)}
        return self.request("POST", "LeadManagement.svc/Leads.Get", json=body) or []

    def iter_leads(self, lookup_name: str, lookup_value: str, page_size: int = 500, **kwargs) -> Iterator[dict]:
        """Yield every matching lead, paging automatically."""
        page = 1
        while True:
            batch = self.search_leads(
                lookup_name, lookup_value, page_index=page, page_size=page_size, **kwargs
            )
            yield from batch
            if len(batch) < page_size:
                return
            page += 1

    def create_lead(self, fields: Mapping[str, Any]) -> str:
        """Create a lead; returns the new lead (prospect) ID."""
        data = self.request("POST", "LeadManagement.svc/Lead.Create", json=to_attributes(fields))
        return data["Message"]["Id"]

    def update_lead(self, lead_id: str, fields: Mapping[str, Any]) -> None:
        self.request(
            "POST",
            "LeadManagement.svc/Lead.Update",
            params={"leadId": lead_id},
            json=to_attributes(fields),
        )

    def upsert_lead(self, fields: Mapping[str, Any], search_by: str = "EmailAddress") -> str:
        """Create the lead, or update it if one already matches ``search_by``. Returns the lead ID."""
        body = to_attributes(fields) + [{"Attribute": "SearchBy", "Value": search_by}]
        data = self.request("POST", "LeadManagement.svc/Lead.CreateOrUpdate", json=body)
        return data["Message"]["Id"]

    # ------------------------------------------------------------ activities

    def get_activity_types(self) -> list[dict]:
        """Activity types configured in the account (use ``ActivityEvent`` codes from here)."""
        return self.request("GET", "ProspectActivity.svc/ActivityTypes.Get")

    def get_lead_activities(
        self,
        lead_id: str,
        activity_event: int | None = None,
        offset: int = 0,
        row_count: int = 100,
    ) -> dict:
        body: dict[str, Any] = {"Paging": {"Offset": offset, "RowCount": row_count}}
        if activity_event is not None:
            body["Parameter"] = {"ActivityEvent": activity_event}
        return self.request(
            "POST", "ProspectActivity.svc/Retrieve", params={"leadId": lead_id}, json=body
        )

    def get_lead_tasks(self, lead_id: str, status: str = "0", page_size: int = 50) -> list[dict]:
        """The lead's tasks with ``status`` "0" (open) or "1" (done). ``Task.svc/Retrieve`` answers HTTP 500 unless the
        parameter carries a StatusCode (checked 28 Nov 2026); DueDate comes back in UTC."""
        body = {"Parameter": {"LookupName": "RelatedEntityId", "LookupValue": lead_id, "StatusCode": status},
                "Columns": {"Include_CSV": ""}, "Sorting": {"ColumnName": "CreatedOn", "Direction": "1"},
                "Paging": {"PageIndex": 1, "PageSize": page_size}}
        return (self.request("POST", "Task.svc/Retrieve", json=body) or {}).get("List") or []

    def post_activity(
        self,
        lead_id: str,
        activity_event: int,
        note: str = "",
        when: datetime | None = None,
        fields: Mapping[str, Any] | None = None,
    ) -> str:
        """Log an activity (call, note, custom event) on a lead. Returns the activity ID."""
        body: dict[str, Any] = {
            "RelatedProspectId": lead_id,
            "ActivityEvent": activity_event,
            "ActivityNote": note,
            "ActivityDateTime": format_datetime(when or datetime.now(timezone.utc)),
        }
        if fields:
            body["Fields"] = [{"SchemaName": k, "Value": v} for k, v in fields.items()]
        data = self.request("POST", "ProspectActivity.svc/Create", json=body)
        return data["Message"]["Id"]

    def iter_activities_by_event(
        self,
        activity_event: int,
        from_dt: datetime,
        to_dt: datetime,
        page_size: int = 1000,
    ) -> Iterator[dict]:
        """Every activity of one type created in ``[from_dt, to_dt]`` across all leads.

        Datetimes are converted to UTC. ``page_size`` is capped at 1000 by the API.
        """
        page = 1
        while True:
            data = self.request(
                "POST",
                "ProspectActivity.svc/CustomActivity/RetrieveByActivityEvent",
                json={
                    "Parameter": {
                        "FromDate": format_datetime(from_dt),
                        "ToDate": format_datetime(to_dt),
                        "ActivityEvent": activity_event,
                    },
                    "Paging": {"PageIndex": page, "PageSize": page_size},
                },
            ) or {}
            batch = data.get("List") or []
            yield from batch
            if len(batch) < page_size:
                return
            page += 1

    def iter_notes_since(self, since: datetime, page_size: int = 1000, timeout_retries: int = 4,
                         retry_wait: float = 10) -> Iterator[dict]:
        """Every lead Note (the Notes tab, not an activity) created at or after ``since``, newest first, each once.

        ``LeadManagement.svc/RetrieveNote`` ignores lead and date filters (checked 11 Nov 2026: LeadId,
        RelatedProspectId, FromDate/ToDate all return the whole account), so it pages from the newest note back and
        stops at the first one older than ``since``. A note added while paging pushes older ones a row down, so a
        note can come twice, never not at all; repeats are dropped. About 1,000 notes cover two days.
        """
        since, seen, page = since.astimezone(timezone.utc), set(), 1
        while True:
            for attempt in range(timeout_retries + 1):
                try:
                    batch = (self.request("POST", "LeadManagement.svc/RetrieveNote",
                                          json={"Parameter": {}, "Paging": {"PageIndex": page, "PageSize": page_size}}) or {}).get("List") or []
                    break
                except LeadSquaredError as exc:  # deep pages sometimes outrun the 30 s timeout when the account is busy;
                    # a 429 is the account-wide limit, spent by other users of the account: wait and read the same page
                    if not ("timed out" in str(exc) or "HTTP 429" in str(exc)) or attempt == timeout_retries:
                        raise
                    time.sleep(retry_wait * (attempt + 1))
            for n in batch:
                t = utc(n.get("CreatedOn"))
                if t and t < since:
                    return
                if n.get("ProspectNoteId") not in seen:
                    seen.add(n.get("ProspectNoteId"))
                    yield n
            if len(batch) < page_size:
                return
            page += 1

    def iter_activities_started(
        self,
        activity_event: int,
        from_dt: datetime,
        to_dt: datetime,
        margin: timedelta = EDIT_MARGIN,
        now: datetime | None = None,
        edited_since: datetime | None = None,
        workers: int = 1,
        keep: Callable[[dict], bool] | None = None,
    ) -> Iterator[dict]:
        """Every activity of one type created (for a call: started) in ``[from_dt, to_dt]``.

        The API's date filter is on ``ModifiedOn``, so a plain query misses activities edited after
        ``to_dt`` and returns older ones edited inside it. This reads edits from ``from_dt`` to
        ``to_dt + margin`` (capped at now), keeps those whose ``CreatedOn`` is in the window and drops
        repeats. An activity with a missing or unreadable ``CreatedOn`` is kept if it was edited in the
        window, so the caller can count it. Windows are read one page at a time (``_iter_unpaged``)
        because paging through a large result skips a few rows.

        With ``edited_since``, only activities edited from then on are read: an incremental refresh of
        a window whose older rows the caller already holds.

        ``workers`` > 1 reads that many days at once (the account logs ~25,000 calls a day, so a
        6-week window takes hours one day at a time); every worker still waits at the shared admission
        gate. ``keep`` filters inside each worker, so only the rows the caller wants are held in memory.
        Rows still come out in day order.
        """
        stop = min(to_dt + margin, now or now_utc())
        windows = []
        day = max(from_dt, edited_since) if edited_since else from_dt
        while day <= stop:
            end = min(day + timedelta(days=1), stop)
            windows.append((day, end))
            if end >= stop:
                break
            day = end

        def read(window: tuple[datetime, datetime], client: LeadSquaredClient = self) -> list[dict]:
            out = []
            for a in client._iter_unpaged(activity_event, *window):
                t = utc(a.get("CreatedOn")) or utc(a.get("ModifiedOn"))
                if t and from_dt <= t <= to_dt and (keep is None or keep(a)):
                    out.append(a)
            return out

        if workers > 1:
            with ThreadPoolExecutor(workers) as pool:
                batches: Iterable[list[dict]] = list(pool.map(lambda w: read(w, self.clone()), windows))
        else:
            batches = map(read, windows)
        seen: set = set()
        for batch in batches:
            for a in batch:
                key = a.get("ProspectActivityId") or a.get("Id")
                if key and key in seen:
                    continue
                seen.add(key)
                yield a

    def clone(self) -> LeadSquaredClient:
        """A client with the same settings and its own HTTP session, for use from another thread."""
        return LeadSquaredClient(self.access_key, self.secret_key, self.host, self.timeout, self.max_retries)

    def _iter_unpaged(self, activity_event: int, from_dt: datetime, to_dt: datetime,
                      page_size: int = 1000) -> Iterator[dict]:
        """``[from_dt, to_dt]`` split into windows small enough to come back in one page each.

        On 5 Oct 2026 a 12,203-row read returned 1 to 3 rows twice and skipped as many, differently on
        each run, so a window with more rows than one page is cut into pieces instead of paged. Pieces
        share their boundary second (times carry milliseconds the filter can't express); the caller
        drops the repeats.
        """
        data = self.request(
            "POST",
            "ProspectActivity.svc/CustomActivity/RetrieveByActivityEvent",
            json={
                "Parameter": {"FromDate": format_datetime(from_dt), "ToDate": format_datetime(to_dt),
                              "ActivityEvent": activity_event},
                "Paging": {"PageIndex": 1, "PageSize": page_size},
            },
        ) or {}
        rows = data.get("List") or []
        total = max(int(data.get("RecordCount") or 0), len(rows))
        seconds = int((to_dt - from_dt).total_seconds())
        if total < page_size:
            yield from rows
        elif seconds < 2:  # can't cut further: page it
            yield from self.iter_activities_by_event(activity_event, from_dt, to_dt, page_size)
        else:
            pieces = min(seconds, -(-total * 3 // (page_size * 2)))  # aim for two-thirds of a page each
            cuts = [from_dt + timedelta(seconds=seconds * k // pieces) for k in range(pieces)] + [to_dt]
            for a, b in zip(cuts, cuts[1:]):
                yield from self._iter_unpaged(activity_event, a, b, page_size)

    # ----------------------------------------------------------------- users

    def get_users(self) -> list[dict]:
        """Sales users / lead owners in the account."""
        return self.request("GET", "UserManagement.svc/Users.Get")

    def get_users_in_group(self, group: str) -> list[dict]:
        """Users whose ``MemberOfGroups`` contains ``group`` (case-insensitive)."""
        g = group.strip().lower()
        return [
            u for u in self.get_users()
            if any(m.strip().lower() == g for m in (u.get("MemberOfGroups") or []))
        ]

    def iter_leads_by_group(self, group: str, columns: Iterable[str] | None = None, **kwargs) -> Iterator[dict]:
        """Yield every lead owned by a member of the given user group, each once.

        Sorted by ``CreatedOn``, which edits don't change: paging by ``ModifiedOn`` while callers edit leads moved rows
        between pages, and on 27 Oct 2026 one owner's 9,558 rows held 840 repeats and missed as many leads.
        """
        kwargs = {"sort_by": "CreatedOn", "descending": False, **kwargs}
        seen: set = set()
        for user in self.get_users_in_group(group):
            for lead in self.iter_leads("OwnerId", user["ID"], page_size=1000, columns=columns, **kwargs):
                if lead.get("ProspectID") not in seen:
                    seen.add(lead.get("ProspectID"))
                    yield lead
