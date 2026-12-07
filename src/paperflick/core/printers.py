"""Installed printers and spooler job counts."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from paperflick.core.job_outcome import SpoolerJob


def brand_printer_name(raw: object) -> str | None:
    """Parse an external or persisted value into a printer name, or None."""
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    return name or None


def resolve_selected_printer(
    selected: str | None,
    installed: Sequence[str],
) -> str | None:
    """Return ``selected`` when it appears in ``installed``; otherwise None."""
    branded = brand_printer_name(selected)
    if branded is None:
        return None
    return branded if branded in installed else None


def system_default_printer() -> str | None:
    """Return the Windows default printer name, or None when unavailable."""
    try:
        return brand_printer_name(_win32_default_printer())
    except Exception:
        return None


def resolve_sidebar_printer(
    selected: str | None,
    installed: Sequence[str],
    *,
    system_default: str | None = None,
) -> str | None:
    """Pick the sidebar radio value.

    Prefer a persisted name that is still installed. When nothing is stored,
    fall back to the system default if it appears in ``installed``. A stale
    stored name (not in ``installed``) leaves the sidebar unmatched so
    persistence can keep the old value.
    """
    matched = resolve_selected_printer(selected, installed)
    if matched is not None:
        return matched
    if brand_printer_name(selected) is not None:
        return None
    return resolve_selected_printer(system_default, installed)


def selected_printer_for_persist(
    ui_choice: str | None,
    stored: str | None,
) -> str | None:
    """Prefer the sidebar choice; keep ``stored`` when the UI has no match (stale)."""
    if ui_choice is not None:
        return ui_choice
    return brand_printer_name(stored)


def list_installed_printers() -> list[str]:
    """Return local and network printer names from Windows, branded as plain str.

    Returns an empty list when pywin32 is missing or enumeration fails.
    """
    try:
        import win32print
    except ImportError:
        return []

    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    try:
        rows = win32print.EnumPrinters(flags, None, 1)
    except Exception:
        return []

    names: list[str] = []
    seen: set[str] = set()
    for row in rows:
        # EnumPrinters level 1: (flags, description, name, comment)
        name = brand_printer_name(row[2] if len(row) > 2 else None)
        if name is None or name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


_UNREADABLE = "无法读取打印队列"


@dataclass(frozen=True, slots=True)
class SpoolerCount:
    """How many jobs are queued for one printer.

    The number includes every job on that printer, including jobs other
    applications submitted.
    """

    jobs: int

    def __post_init__(self) -> None:
        if self.jobs < 0:
            raise ValueError("job count must be non-negative")


@dataclass(frozen=True, slots=True)
class ProbeFailed:
    """The spooler job count could not be read."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("ProbeFailed requires a reason")


def count_spooler_jobs(
    printer: str | None,
    *,
    read_jobs: Callable[[str], int] | None = None,
    default_printer: Callable[[], str] | None = None,
) -> SpoolerCount | ProbeFailed:
    """Return the job count for ``printer``. A blank name uses the default printer.

    A hook exception, a missing name, or a negative count becomes ``ProbeFailed``.
    This function does not raise.
    """
    reader = read_jobs if read_jobs is not None else _win32_read_jobs
    default = default_printer if default_printer is not None else _win32_default_printer
    try:
        name = brand_printer_name(printer)
        if name is None:
            name = brand_printer_name(default())
        if name is None:
            return ProbeFailed(_UNREADABLE)
        jobs = reader(name)
    except Exception:
        return ProbeFailed(_UNREADABLE)
    if isinstance(jobs, bool) or not isinstance(jobs, int) or jobs < 0:
        return ProbeFailed(_UNREADABLE)
    return SpoolerCount(jobs)


def _win32_default_printer() -> str:
    import win32print

    return str(win32print.GetDefaultPrinter())


def _win32_read_jobs(name: str) -> int:
    import win32print

    handle = win32print.OpenPrinter(name)
    try:
        info = win32print.GetPrinter(handle, 2)
        jobs = info["cJobs"]
    finally:
        win32print.ClosePrinter(handle)
    if isinstance(jobs, bool) or not isinstance(jobs, int):
        raise TypeError("cJobs is not an int")
    return jobs


def list_spooler_jobs(
    printer: str | None,
    *,
    read_jobs: Callable[[str], Sequence[SpoolerJob]] | None = None,
    default_printer: Callable[[], str] | None = None,
) -> tuple[SpoolerJob, ...] | ProbeFailed:
    """Return Spooler jobs for ``printer``. Blank name uses the default printer."""
    reader = read_jobs if read_jobs is not None else _win32_enum_jobs
    default = default_printer if default_printer is not None else _win32_default_printer
    try:
        name = brand_printer_name(printer)
        if name is None:
            name = brand_printer_name(default())
        if name is None:
            return ProbeFailed(_UNREADABLE)
        rows = tuple(reader(name))
    except Exception:
        return ProbeFailed(_UNREADABLE)
    return rows


def read_printer_status(
    printer: str | None,
    *,
    read_status: Callable[[str], int] | None = None,
    default_printer: Callable[[], str] | None = None,
) -> int | ProbeFailed:
    """Return win32 printer status bits, or ProbeFailed when unreadable."""
    reader = read_status if read_status is not None else _win32_printer_status
    default = default_printer if default_printer is not None else _win32_default_printer
    try:
        name = brand_printer_name(printer)
        if name is None:
            name = brand_printer_name(default())
        if name is None:
            return ProbeFailed(_UNREADABLE)
        status = reader(name)
    except Exception:
        return ProbeFailed(_UNREADABLE)
    if isinstance(status, bool) or not isinstance(status, int) or status < 0:
        return ProbeFailed(_UNREADABLE)
    return status


def delete_spooler_job(printer: str | None, job_id: int) -> bool:
    """Delete one Spooler job. Return False when the printer or job cannot be cleared."""
    try:
        name = brand_printer_name(printer)
        if name is None:
            name = brand_printer_name(_win32_default_printer())
        if name is None:
            return False
        return _win32_delete_job(name, job_id)
    except Exception:
        return False


@dataclass(frozen=True, slots=True)
class SpoolerCleared:
    """How many Spooler jobs were cancelled for one printer."""

    deleted: int
    failed: int

    def __post_init__(self) -> None:
        if self.deleted < 0 or self.failed < 0:
            raise ValueError("clear counts must be non-negative")


@dataclass(frozen=True, slots=True)
class SpoolerClearFailed:
    """The printer queue could not be listed or targeted."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("SpoolerClearFailed requires a reason")


def clear_spooler_jobs(
    printer: str | None,
    *,
    list_jobs: Callable[[str | None], tuple[SpoolerJob, ...] | ProbeFailed] | None = None,
    delete_job: Callable[[str | None, int], bool] | None = None,
    purge_printer: Callable[[str | None], bool] | None = None,
) -> SpoolerCleared | SpoolerClearFailed:
    """Cancel every job on ``printer``. Does not restart the Spooler service.

    Tries per-job cancel/delete, then a printer purge. Remaining jobs count as
    failed. ``printer`` None / blank uses the Windows default printer name.
    """
    reader = list_jobs if list_jobs is not None else list_spooler_jobs
    remover = delete_job if delete_job is not None else _cancel_and_delete_job
    purger = purge_printer if purge_printer is not None else purge_spooler_printer
    observed = reader(printer)
    if isinstance(observed, ProbeFailed):
        return SpoolerClearFailed(observed.reason)
    if not observed:
        return SpoolerCleared(deleted=0, failed=0)
    attempted = len(observed)
    for job in observed:
        remover(printer, job.job_id)
    purger(printer)
    leftover = reader(printer)
    if isinstance(leftover, ProbeFailed):
        return SpoolerClearFailed(leftover.reason)
    failed = len(leftover)
    deleted = max(0, attempted - failed)
    return SpoolerCleared(deleted=deleted, failed=failed)


def format_spooler_clear_status(result: SpoolerCleared | SpoolerClearFailed) -> str:
    """Status-line copy for a clear-queue attempt."""
    if isinstance(result, SpoolerClearFailed):
        return f"清空打印队列失败：{result.reason}"
    if result.deleted == 0 and result.failed == 0:
        return "打印队列已为空"
    if result.failed == 0:
        return f"已清空打印队列：取消 {result.deleted} 个作业"
    if result.deleted == 0:
        return (
            f"清空打印队列失败：仍有 {result.failed} 个作业"
            "（可试「重启打印池」）"
        )
    return (
        f"已取消 {result.deleted} 个作业，仍有 {result.failed} 个"
        "（可试「重启打印池」）"
    )


@dataclass(frozen=True, slots=True)
class SpoolerRestarted:
    """The Windows Print Spooler service was restarted."""


@dataclass(frozen=True, slots=True)
class SpoolerRestartFailed:
    """The Spooler service could not be restarted."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("SpoolerRestartFailed requires a reason")


def restart_print_spooler(
    *,
    restart: Callable[[], None] | None = None,
) -> SpoolerRestarted | SpoolerRestartFailed:
    """Restart the Windows Print Spooler. Cancels jobs on every local printer."""
    runner = restart if restart is not None else _win32_restart_spooler
    try:
        runner()
    except Exception as exc:
        detail = " ".join(str(exc).split())[:120]
        if detail:
            return SpoolerRestartFailed(f"无法重启打印池：{detail}")
        return SpoolerRestartFailed("无法重启打印池")
    return SpoolerRestarted()


def format_spooler_restart_status(
    result: SpoolerRestarted | SpoolerRestartFailed,
) -> str:
    """Status-line copy for a Spooler restart attempt."""
    if isinstance(result, SpoolerRestartFailed):
        return result.reason
    return "已重启打印池"


def purge_spooler_printer(printer: str | None) -> bool:
    """Purge all jobs on ``printer``. Return False when the call is refused."""
    try:
        name = brand_printer_name(printer)
        if name is None:
            name = brand_printer_name(_win32_default_printer())
        if name is None:
            return False
        return _win32_purge_printer(name)
    except Exception:
        return False


def _cancel_and_delete_job(printer: str | None, job_id: int) -> bool:
    """Cancel then delete one job. Return True when both calls run without raise."""
    try:
        name = brand_printer_name(printer)
        if name is None:
            name = brand_printer_name(_win32_default_printer())
        if name is None:
            return False
        return _win32_cancel_and_delete_job(name, job_id)
    except Exception:
        return False


def _win32_enum_jobs(name: str) -> tuple[SpoolerJob, ...]:
    import win32print

    handle = win32print.OpenPrinter(name)
    try:
        raw_jobs = win32print.EnumJobs(handle, 0, -1, 1)
    finally:
        win32print.ClosePrinter(handle)
    rows: list[SpoolerJob] = []
    for raw in raw_jobs or ():
        job_id = int(raw.get("JobId", 0))
        document = str(raw.get("pDocument") or "")
        status = int(raw.get("Status") or 0)
        if job_id <= 0:
            continue
        rows.append(SpoolerJob(job_id=job_id, document=document, status=status))
    return tuple(rows)


def _win32_printer_status(name: str) -> int:
    import win32print

    handle = win32print.OpenPrinter(name)
    try:
        info = win32print.GetPrinter(handle, 2)
        status = info["Status"]
    finally:
        win32print.ClosePrinter(handle)
    return int(status)


def _win32_delete_job(name: str, job_id: int) -> bool:
    import win32print

    handle = win32print.OpenPrinter(name)
    try:
        win32print.SetJob(handle, job_id, 0, None, win32print.JOB_CONTROL_DELETE)
    finally:
        win32print.ClosePrinter(handle)
    return True


def _win32_cancel_and_delete_job(name: str, job_id: int) -> bool:
    import win32print

    handle = win32print.OpenPrinter(name)
    try:
        for control in (win32print.JOB_CONTROL_CANCEL, win32print.JOB_CONTROL_DELETE):
            try:
                win32print.SetJob(handle, job_id, 0, None, control)
            except Exception:
                pass
    finally:
        win32print.ClosePrinter(handle)
    return True


def _win32_purge_printer(name: str) -> bool:
    import win32print

    handle = win32print.OpenPrinter(name)
    try:
        win32print.SetPrinter(handle, 0, None, win32print.PRINTER_CONTROL_PURGE)
    finally:
        win32print.ClosePrinter(handle)
    return True


def _win32_restart_spooler() -> None:
    import win32serviceutil

    win32serviceutil.RestartService("Spooler")
