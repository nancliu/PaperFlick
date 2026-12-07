"""Clearing the selected printer's Spooler queue and restarting the service."""

from __future__ import annotations

from paperflick.core.job_outcome import SpoolerJob
from paperflick.core.printers import (
    ProbeFailed,
    SpoolerCleared,
    SpoolerClearFailed,
    SpoolerRestarted,
    SpoolerRestartFailed,
    clear_spooler_jobs,
    format_spooler_clear_status,
    format_spooler_restart_status,
    restart_print_spooler,
)


def test_clear_deletes_every_listed_job() -> None:
    remaining = {
        1: SpoolerJob(job_id=1, document="a.pdf", status=0),
        2: SpoolerJob(job_id=2, document="b.pdf", status=2),
    }

    def list_jobs(_printer: str | None) -> tuple[SpoolerJob, ...]:
        return tuple(remaining.values())

    def delete_job(_printer: str | None, job_id: int) -> bool:
        remaining.pop(job_id, None)
        return True

    result = clear_spooler_jobs(
        "HP Laser",
        list_jobs=list_jobs,
        delete_job=delete_job,
        purge_printer=lambda _p: True,
    )
    assert result == SpoolerCleared(deleted=2, failed=0)
    assert format_spooler_clear_status(result) == "已清空打印队列：取消 2 个作业"


def test_clear_reports_partial_and_empty() -> None:
    empty = clear_spooler_jobs(
        "HP Laser",
        list_jobs=lambda _p: (),
        delete_job=lambda _p, _id: True,
        purge_printer=lambda _p: True,
    )
    assert empty == SpoolerCleared(0, 0)
    assert format_spooler_clear_status(empty) == "打印队列已为空"

    remaining = {
        1: SpoolerJob(1, "a.pdf", 0),
        2: SpoolerJob(2, "b.pdf", 0),
    }

    def list_jobs(_printer: str | None) -> tuple[SpoolerJob, ...]:
        return tuple(remaining.values())

    def delete_job(_printer: str | None, job_id: int) -> bool:
        if job_id == 1:
            remaining.pop(1, None)
            return True
        return False

    partial = clear_spooler_jobs(
        "HP Laser",
        list_jobs=list_jobs,
        delete_job=delete_job,
        purge_printer=lambda _p: False,
    )
    assert partial == SpoolerCleared(deleted=1, failed=1)
    assert "仍有 1 个" in format_spooler_clear_status(partial)
    assert "重启打印池" in format_spooler_clear_status(partial)


def test_clear_fails_when_queue_unreadable() -> None:
    result = clear_spooler_jobs(
        "HP Laser",
        list_jobs=lambda _p: ProbeFailed("无法读取打印队列"),
        delete_job=lambda _p, _id: True,
        purge_printer=lambda _p: True,
    )
    assert isinstance(result, SpoolerClearFailed)
    assert format_spooler_clear_status(result) == "清空打印队列失败：无法读取打印队列"


def test_restart_spooler_status_copy() -> None:
    assert format_spooler_restart_status(SpoolerRestarted()) == "已重启打印池"
    ok = restart_print_spooler(restart=lambda: None)
    assert ok == SpoolerRestarted()

    def boom() -> None:
        raise OSError("access denied")

    failed = restart_print_spooler(restart=boom)
    assert isinstance(failed, SpoolerRestartFailed)
    assert "无法重启打印池" in format_spooler_restart_status(failed)
