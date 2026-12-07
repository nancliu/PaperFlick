"""Classify Spooler Job Outcome without owning Batch scheduling."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

REASON_PRINTER_ERROR = "打印机报错"
REASON_PAPER_OUT = "缺纸"
REASON_OFFLINE = "打印机离线"
REASON_USER_INTERVENTION = "需要用户干预"
REASON_TIMEOUT = "打印队列超时"
REASON_NOT_QUEUED = "未进入打印队列"
REASON_STOPPED = "已停止"
REASON_DELETE_NOTE = "；错误作业未能清除"

# win32print JOB_STATUS_* bits (kept numeric so tests need no pywin32).
_JOB_ERROR = 0x00000002
_JOB_OFFLINE = 0x00000020
_JOB_PAPEROUT = 0x00000040
_JOB_PRINTED = 0x00000080
_JOB_BLOCKED_DEVQ = 0x00000200
_JOB_USER_INTERVENTION = 0x00000400
_JOB_COMPLETE = 0x00001000

_JOB_FAIL_BITS = (
    _JOB_ERROR | _JOB_OFFLINE | _JOB_PAPEROUT | _JOB_BLOCKED_DEVQ | _JOB_USER_INTERVENTION
)
_JOB_DONE_BITS = _JOB_PRINTED | _JOB_COMPLETE

# win32print PRINTER_STATUS_* bits used for printer-wide faults.
_PRINTER_ERROR = 0x00000002
_PRINTER_PAPER_JAM = 0x00000008
_PRINTER_PAPER_OUT = 0x00000010
_PRINTER_PAPER_PROBLEM = 0x00000040
_PRINTER_OFFLINE = 0x00000080
_PRINTER_USER_INTERVENTION = 0x00100000
_PRINTER_DOOR_OPEN = 0x00400000
_PRINTER_NOT_AVAILABLE = 0x00001000

_PRINTER_FAULT_BITS = (
    _PRINTER_ERROR
    | _PRINTER_PAPER_JAM
    | _PRINTER_PAPER_OUT
    | _PRINTER_PAPER_PROBLEM
    | _PRINTER_OFFLINE
    | _PRINTER_USER_INTERVENTION
    | _PRINTER_DOOR_OPEN
    | _PRINTER_NOT_AVAILABLE
)


@dataclass(frozen=True, slots=True)
class SpoolerJob:
    """One queue row as seen by EnumJobs."""

    job_id: int
    document: str
    status: int


@dataclass(frozen=True, slots=True)
class JobSucceeded:
    """Tracked Print Job finished without error bits."""


@dataclass(frozen=True, slots=True)
class JobFailed:
    """Job Outcome failure. ``delete_job_id`` is set when the error job should be removed."""

    reason: str
    delete_job_id: int | None = None

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("JobFailed requires a reason")


@dataclass(frozen=True, slots=True)
class JobPending:
    """Still watching. May newly resolve ``tracked_id`` / ``ever_seen``."""

    tracked_id: int | None = None
    ever_seen: bool = False


JobOutcome = JobSucceeded | JobFailed | JobPending

OUTCOME_POLL_SECONDS = 0.5
OUTCOME_TIMEOUT_SECONDS = 180.0


def classify_job_outcome(
    *,
    jobs: Sequence[SpoolerJob],
    printer_status: int,
    before_ids: frozenset[int],
    tracked_id: int | None,
    document: str,
    ever_seen: bool,
    timed_out: bool,
) -> JobOutcome:
    """Return the Job Outcome for one pending live handoff.

    Foreign jobs' error bits are ignored. Printer-wide faults fail the item
    under watch. A timed-out healthy job is failed without a delete request.
    """
    resolved_id, seen = _resolve_track(
        jobs,
        before_ids=before_ids,
        tracked_id=tracked_id,
        document=document,
        ever_seen=ever_seen,
    )
    tracked = _find_job(jobs, resolved_id) if resolved_id is not None else None

    if tracked is not None:
        job_fail = _job_fail_reason(tracked.status)
        if job_fail is not None:
            return JobFailed(job_fail, delete_job_id=tracked.job_id)

    if tracked is not None and (tracked.status & _JOB_DONE_BITS) and not (
        tracked.status & _JOB_FAIL_BITS
    ):
        return JobSucceeded()

    if seen and tracked is None:
        return JobSucceeded()

    printer_fail = _printer_fail_reason(printer_status)
    if printer_fail is not None:
        delete_id = tracked.job_id if tracked is not None else resolved_id
        return JobFailed(printer_fail, delete_job_id=delete_id)

    if timed_out:
        if not seen:
            return JobFailed(REASON_NOT_QUEUED, delete_job_id=None)
        return JobFailed(REASON_TIMEOUT, delete_job_id=None)

    return JobPending(tracked_id=resolved_id, ever_seen=seen)


def _resolve_track(
    jobs: Sequence[SpoolerJob],
    *,
    before_ids: frozenset[int],
    tracked_id: int | None,
    document: str,
    ever_seen: bool,
) -> tuple[int | None, bool]:
    if tracked_id is not None:
        if _find_job(jobs, tracked_id) is not None:
            return tracked_id, True
        # A known Spooler id that vanished is treated as seen (completed or removed).
        return tracked_id, True

    newcomers = [job for job in jobs if job.job_id not in before_ids]
    if not newcomers:
        return None, ever_seen
    named = [job for job in newcomers if _document_matches(job.document, document)]
    if not named:
        return None, ever_seen
    return named[0].job_id, True


def _find_job(jobs: Sequence[SpoolerJob], job_id: int) -> SpoolerJob | None:
    for job in jobs:
        if job.job_id == job_id:
            return job
    return None


def _document_matches(job_document: str, expected: str) -> bool:
    left = job_document.strip().casefold()
    right = expected.strip().casefold()
    if not left or not right:
        return False
    return left == right or left.endswith(right) or right.endswith(left)


def _job_fail_reason(status: int) -> str | None:
    if status & _JOB_PAPEROUT:
        return REASON_PAPER_OUT
    if status & _JOB_OFFLINE:
        return REASON_OFFLINE
    if status & _JOB_USER_INTERVENTION:
        return REASON_USER_INTERVENTION
    if status & (_JOB_ERROR | _JOB_BLOCKED_DEVQ):
        return REASON_PRINTER_ERROR
    return None


def _printer_fail_reason(status: int) -> str | None:
    if not (status & _PRINTER_FAULT_BITS):
        return None
    if status & (_PRINTER_PAPER_OUT | _PRINTER_PAPER_JAM | _PRINTER_PAPER_PROBLEM):
        return REASON_PAPER_OUT
    if status & _PRINTER_OFFLINE:
        return REASON_OFFLINE
    if status & _PRINTER_USER_INTERVENTION:
        return REASON_USER_INTERVENTION
    return REASON_PRINTER_ERROR
