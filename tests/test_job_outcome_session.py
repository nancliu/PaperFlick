"""BatchSession Job Outcome watch at the session seam."""

from __future__ import annotations

from pathlib import Path

from paperflick.core.batch import (
    AddPaths,
    BatchPhase,
    BatchPrefs,
    BatchSession,
    ItemStatus,
    StartBatch,
    StopBatch,
)
from paperflick.core.job_outcome import (
    REASON_NOT_QUEUED,
    REASON_PRINTER_ERROR,
    REASON_STOPPED,
    REASON_TIMEOUT,
    SpoolerJob,
)
from paperflick.core.printers import SpoolerCount
from paperflick.core.submit import DryRunSubmit, SubmitFailed, SubmitScript

_JOB_ERROR = 0x00000002
_JOB_PRINTING = 0x00000010


def _prefs(*, dry_run: bool = False, wait: bool = False, interval: float = 1.0) -> BatchPrefs:
    return BatchPrefs(
        interval_seconds=interval,
        wait_for_empty_queue=wait,
        dry_run=dry_run,
        selected_printer="HP Laser",
    )


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF")
    return path


def _session(
    *,
    jobs_seq: list[tuple[SpoolerJob, ...]] | None = None,
    printer_status: int = 0,
    deleted: list[int] | None = None,
) -> BatchSession:
    queue = list(jobs_seq or [])
    deleted_ids = deleted if deleted is not None else []

    def list_jobs(_printer: str | None) -> tuple[SpoolerJob, ...]:
        if not queue:
            return ()
        return queue.pop(0)

    def status(_printer: str | None) -> int:
        return printer_status

    def delete_job(_printer: str | None, job_id: int) -> bool:
        deleted_ids.append(job_id)
        return True

    return BatchSession(
        submit_factory=lambda _prefs: DryRunSubmit(),
        spooler=lambda _p: SpoolerCount(0),
        list_jobs=list_jobs,
        printer_status=status,
        delete_job=delete_job,
    )


def test_live_success_after_job_appears_then_leaves(tmp_path: Path) -> None:
    printing = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTING)
    # First tuple is the pre-submit snapshot; then appear; then leave.
    session = _session(jobs_seq=[(), (printing,), ()])
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf")]))
    session.apply(StartBatch(_prefs()))
    assert session.snapshot().items[0].status is ItemStatus.PRINTING
    assert clock.advance()
    assert session.snapshot().items[0].status is ItemStatus.PRINTING
    assert clock.advance()
    snap = session.snapshot()
    assert snap.items[0].status is ItemStatus.SUCCESS
    assert snap.phase is BatchPhase.IDLE


def test_live_job_error_fails_and_deletes(tmp_path: Path) -> None:
    deleted: list[int] = []
    bad = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_ERROR)
    session = _session(jobs_seq=[(), (bad,)], deleted=deleted)
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf")]))
    session.apply(StartBatch(_prefs()))
    assert clock.advance()
    item = session.snapshot().items[0]
    assert item.status is ItemStatus.FAILED
    assert item.failure_reason == REASON_PRINTER_ERROR
    assert deleted == [7]


def test_dry_run_skips_outcome_probes(tmp_path: Path) -> None:
    def boom_list(_printer: str | None) -> tuple[SpoolerJob, ...]:
        raise AssertionError("dry run must not list jobs")

    session = BatchSession(
        submit_factory=lambda _prefs: DryRunSubmit(),
        list_jobs=boom_list,
        printer_status=lambda _p: 0,
    )
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf")]))
    session.apply(StartBatch(_prefs(dry_run=True)))
    assert session.snapshot().items[0].status is ItemStatus.SUCCESS
    assert clock.drain() == 0


def test_stop_during_watch_fails_printing_item(tmp_path: Path) -> None:
    printing = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTING)
    session = _session(jobs_seq=[(), (printing,), (printing,), (printing,)])
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf"), _touch(tmp_path / "b.pdf")]))
    session.apply(StartBatch(_prefs()))
    assert session.snapshot().items[0].status is ItemStatus.PRINTING
    session.apply(StopBatch())
    snap = session.snapshot()
    assert snap.phase is BatchPhase.IDLE
    assert snap.items[0].status is ItemStatus.FAILED
    assert snap.items[0].failure_reason == REASON_STOPPED
    assert snap.items[1].status is ItemStatus.WAITING
    assert clock.advance() is False


def test_timeout_fails_healthy_job_without_delete(tmp_path: Path) -> None:
    deleted: list[int] = []
    printing = SpoolerJob(job_id=7, document="a.pdf", status=_JOB_PRINTING)
    calls = {"n": 0}

    def list_jobs(_printer: str | None) -> tuple[SpoolerJob, ...]:
        calls["n"] += 1
        if calls["n"] == 1:
            return ()
        return (printing,)

    session = BatchSession(
        submit_factory=lambda _prefs: DryRunSubmit(),
        spooler=lambda _p: SpoolerCount(0),
        list_jobs=list_jobs,
        printer_status=lambda _p: 0,
        delete_job=lambda _p, job_id: deleted.append(job_id) or True,
        outcome_timeout_seconds=1.0,
        outcome_poll_seconds=0.5,
    )
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf")]))
    session.apply(StartBatch(_prefs()))
    assert clock.advance()  # 0.5s — pending, seen
    assert session.snapshot().items[0].status is ItemStatus.PRINTING
    assert clock.advance()  # 1.0s — timeout
    item = session.snapshot().items[0]
    assert item.status is ItemStatus.FAILED
    assert item.failure_reason == REASON_TIMEOUT
    assert deleted == []


def test_never_seen_at_timeout_is_not_queued(tmp_path: Path) -> None:
    session = BatchSession(
        submit_factory=lambda _prefs: DryRunSubmit(),
        spooler=lambda _p: SpoolerCount(0),
        list_jobs=lambda _p: (),
        printer_status=lambda _p: 0,
        outcome_timeout_seconds=0.5,
        outcome_poll_seconds=0.5,
    )
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf")]))
    session.apply(StartBatch(_prefs()))
    assert session.snapshot().items[0].status is ItemStatus.PRINTING
    assert clock.advance()
    item = session.snapshot().items[0]
    assert item.status is ItemStatus.FAILED
    assert item.failure_reason == REASON_NOT_QUEUED


def test_engine_failure_still_immediate(tmp_path: Path) -> None:
    session = BatchSession(
        submit_factory=lambda _prefs: DryRunSubmit(SubmitScript((SubmitFailed("缺纸"),))),
        list_jobs=lambda _p: (_ for _ in ()).throw(AssertionError("no list")),
    )
    clock = session.manual_clock
    assert clock is not None
    session.apply(AddPaths([_touch(tmp_path / "a.pdf")]))
    session.apply(StartBatch(_prefs()))
    assert session.snapshot().items[0].status is ItemStatus.FAILED
    assert session.snapshot().items[0].failure_reason == "缺纸"
