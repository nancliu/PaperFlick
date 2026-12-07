"""Job Outcome classification at the pure spooler seam."""

from __future__ import annotations

from paperflick.core.job_outcome import (
    REASON_NOT_QUEUED,
    REASON_PAPER_OUT,
    REASON_PRINTER_ERROR,
    REASON_TIMEOUT,
    JobFailed,
    JobPending,
    JobSucceeded,
    SpoolerJob,
    classify_job_outcome,
)

# Status bits mirror win32print without importing it in unit tests.
_JOB_ERROR = 0x00000002
_JOB_PRINTING = 0x00000010
_JOB_PAPEROUT = 0x00000040
_JOB_PRINTED = 0x00000080
_JOB_COMPLETE = 0x00001000
_PRINTER_PAPER_OUT = 0x00000008
_PRINTER_OK = 0


def test_tracked_job_gone_is_success() -> None:
    result = classify_job_outcome(
        jobs=(),
        printer_status=_PRINTER_OK,
        before_ids=frozenset({1}),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert result == JobSucceeded()


def test_printed_bit_without_error_is_success() -> None:
    job = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTED | _JOB_COMPLETE)
    result = classify_job_outcome(
        jobs=(job,),
        printer_status=_PRINTER_OK,
        before_ids=frozenset(),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert result == JobSucceeded()


def test_job_error_fails_and_requests_delete() -> None:
    job = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_ERROR | _JOB_PRINTING)
    result = classify_job_outcome(
        jobs=(job,),
        printer_status=_PRINTER_OK,
        before_ids=frozenset(),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert isinstance(result, JobFailed)
    assert result.reason == REASON_PRINTER_ERROR
    assert result.delete_job_id == 7


def test_job_paperout_fails() -> None:
    job = SpoolerJob(job_id=3, document="b.pdf", status=_JOB_PAPEROUT)
    result = classify_job_outcome(
        jobs=(job,),
        printer_status=_PRINTER_OK,
        before_ids=frozenset(),
        tracked_id=3,
        document="b.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert isinstance(result, JobFailed)
    assert result.reason == REASON_PAPER_OUT
    assert result.delete_job_id == 3


def test_printer_wide_paper_out_fails_watched_item() -> None:
    job = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTING)
    result = classify_job_outcome(
        jobs=(job,),
        printer_status=_PRINTER_PAPER_OUT,
        before_ids=frozenset(),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert isinstance(result, JobFailed)
    assert result.reason == REASON_PAPER_OUT
    assert result.delete_job_id == 7


def test_other_jobs_error_does_not_fail_ours() -> None:
    ours = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTING)
    other = SpoolerJob(job_id=9, document="other.pdf", status=_JOB_ERROR)
    result = classify_job_outcome(
        jobs=(ours, other),
        printer_status=_PRINTER_OK,
        before_ids=frozenset({9}),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert isinstance(result, JobPending)


def test_unmatched_single_newcomer_is_not_adopted() -> None:
    foreign = SpoolerJob(job_id=9, document="other.pdf", status=_JOB_ERROR)
    result = classify_job_outcome(
        jobs=(foreign,),
        printer_status=_PRINTER_OK,
        before_ids=frozenset(),
        tracked_id=None,
        document="a.pdf",
        ever_seen=False,
        timed_out=False,
    )
    assert isinstance(result, JobPending)
    assert result.tracked_id is None
    assert result.ever_seen is False


def test_gone_job_wins_over_stale_printer_fault() -> None:
    result = classify_job_outcome(
        jobs=(),
        printer_status=_PRINTER_PAPER_OUT,
        before_ids=frozenset(),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=False,
    )
    assert result == JobSucceeded()


def test_timeout_without_error_fails_without_delete() -> None:
    job = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTING)
    result = classify_job_outcome(
        jobs=(job,),
        printer_status=_PRINTER_OK,
        before_ids=frozenset(),
        tracked_id=7,
        document="a.pdf",
        ever_seen=True,
        timed_out=True,
    )
    assert result == JobFailed(REASON_TIMEOUT, delete_job_id=None)


def test_never_seen_at_timeout_is_not_queued() -> None:
    result = classify_job_outcome(
        jobs=(),
        printer_status=_PRINTER_OK,
        before_ids=frozenset({1, 2}),
        tracked_id=None,
        document="a.pdf",
        ever_seen=False,
        timed_out=True,
    )
    assert result == JobFailed(REASON_NOT_QUEUED, delete_job_id=None)


def test_new_job_matching_document_becomes_pending_with_id() -> None:
    job = SpoolerJob(job_id=42, document="scan.pdf", status=_JOB_PRINTING)
    result = classify_job_outcome(
        jobs=(job,),
        printer_status=_PRINTER_OK,
        before_ids=frozenset({1}),
        tracked_id=None,
        document="scan.pdf",
        ever_seen=False,
        timed_out=False,
    )
    assert isinstance(result, JobPending)
    assert result.tracked_id == 42
    assert result.ever_seen is True
