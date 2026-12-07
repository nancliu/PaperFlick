"""BatchSession: single writer for Print Item list + Batch lifecycle."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from paperflick.core.batch.clock import CancelAfter, ManualClock, ScheduleAfter
from paperflick.core.batch.commands import BatchCommand, StopBatch
from paperflick.core.batch.events import (
    BatchEvent,
    CountsChanged,
    ItemsChanged,
    ItemStatusChanged,
    PhaseChanged,
    RunReported,
)
from paperflick.core.batch.gate import SpoolerProbe, SubmitNext, WaitInterval, gate_decision
from paperflick.core.batch.ledger import RunLedger, apply_handoff
from paperflick.core.batch.prefs import BatchPrefs
from paperflick.core.batch.reduce import reduce
from paperflick.core.batch.state import BatchSnapshot, BatchState, count_statuses, snapshot_from
from paperflick.core.batch.types import BatchPhase, ItemId, ItemStatus, PrintItem
from paperflick.core.job_outcome import (
    OUTCOME_POLL_SECONDS,
    OUTCOME_TIMEOUT_SECONDS,
    REASON_DELETE_NOTE,
    REASON_STOPPED,
    JobFailed,
    JobPending,
    JobSucceeded,
    SpoolerJob,
    classify_job_outcome,
)
from paperflick.core.printers import (
    count_spooler_jobs,
    delete_spooler_job,
    list_spooler_jobs,
    read_printer_status,
)
from paperflick.core.submit import (
    PrintSubmitPort,
    SubmitFailed,
    SubmitOk,
    SubmitRequest,
    choose_submit_port,
)

EventListener = Callable[[BatchEvent], None]


class ListJobs(Protocol):
    def __call__(self, printer: str | None) -> Sequence[SpoolerJob]:
        """Return current Spooler jobs for ``printer`` (None = default)."""


class PrinterStatus(Protocol):
    def __call__(self, printer: str | None) -> int:
        """Return win32 printer status bits."""


class DeleteJob(Protocol):
    def __call__(self, printer: str | None, job_id: int) -> bool:
        """Delete one Spooler job. Return True when the delete call succeeded."""


@dataclass
class _PendingOutcome:
    """Live handoff waiting for Job Outcome on the batch clock."""

    index: int
    item_id: ItemId
    before_ids: frozenset[int]
    document: str
    tracked_id: int | None
    ever_seen: bool
    elapsed_seconds: float


class BatchSession:
    """Deep facade: apply / snapshot / subscribe. Owns reduce, clock, submit port."""

    def __init__(
        self,
        *,
        submit_factory: Callable[[BatchPrefs], PrintSubmitPort] | None = None,
        schedule_after: ScheduleAfter | None = None,
        cancel_after: CancelAfter | None = None,
        spooler: SpoolerProbe | None = None,
        list_jobs: ListJobs | None = None,
        printer_status: PrinterStatus | None = None,
        delete_job: DeleteJob | None = None,
        outcome_poll_seconds: float = OUTCOME_POLL_SECONDS,
        outcome_timeout_seconds: float = OUTCOME_TIMEOUT_SECONDS,
    ) -> None:
        self._state = BatchState()
        self._listeners: list[EventListener] = []
        self._submit_factory = submit_factory or choose_submit_port
        self._submitter: PrintSubmitPort | None = None
        self._ledger = RunLedger()
        self._spooler: SpoolerProbe = spooler if spooler is not None else count_spooler_jobs
        self._list_jobs: ListJobs = list_jobs if list_jobs is not None else _default_list_jobs
        self._printer_status: PrinterStatus = (
            printer_status if printer_status is not None else _default_printer_status
        )
        self._delete_job: DeleteJob = delete_job if delete_job is not None else delete_spooler_job
        self._outcome_poll_seconds = max(0.05, outcome_poll_seconds)
        self._outcome_timeout_seconds = max(self._outcome_poll_seconds, outcome_timeout_seconds)
        self._tick_handle: Any = None
        self._outcome_handle: Any = None
        self._pending: _PendingOutcome | None = None
        self._manual: ManualClock | None = None
        if schedule_after is None or cancel_after is None:
            self._manual = ManualClock()
            self._schedule_after = self._manual.schedule
            self._cancel_after = self._manual.cancel
        else:
            self._schedule_after = schedule_after
            self._cancel_after = cancel_after

    @property
    def manual_clock(self) -> ManualClock | None:
        """Test hook when no external scheduler was injected."""
        return self._manual

    def subscribe(self, listener: EventListener) -> Callable[[], None]:
        """Register UI listener. Returns unsubscribe. Do not call apply re-entrantly."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def snapshot(self) -> BatchSnapshot:
        """Read-only view of current Batch state."""
        return snapshot_from(self._state)

    def apply(self, command: BatchCommand) -> None:
        """Apply a user command. May schedule clock work for Start/Resume."""
        was_idle = self._state.phase is BatchPhase.IDLE
        stopping = isinstance(command, StopBatch) and self._state.phase is not BatchPhase.IDLE
        events: list[BatchEvent]
        self._state, events = reduce(self._state, command)
        self._emit_all(events)

        if was_idle and self._state.phase is BatchPhase.RUNNING:
            prefs = self._state.prefs
            if prefs is None:
                raise RuntimeError("Batch started without prefs")
            self._ledger = RunLedger()
            self._submitter = self._submit_factory(prefs)
            self._clear_pending()
            self._cancel_pending_tick()
            self._submit_next()
        elif self._state.phase is BatchPhase.PAUSED:
            self._cancel_pending_tick()
            self._cancel_outcome_tick()
        elif self._state.phase is BatchPhase.IDLE:
            if stopping:
                self._fail_pending_stopped()
            else:
                self._clear_pending()
            self._cancel_pending_tick()
            self._submitter = None
        elif self._state.phase is BatchPhase.RUNNING and self._pending is not None:
            if self._outcome_handle is None:
                self._schedule_outcome_tick()
        elif self._state.phase is BatchPhase.RUNNING and self._tick_handle is None:
            self._schedule_next_tick()

    def _emit_all(self, events: list[BatchEvent]) -> None:
        for event in events:
            for listener in list(self._listeners):
                listener(event)

    def _cancel_pending_tick(self) -> None:
        if self._tick_handle is not None:
            self._cancel_after(self._tick_handle)
            self._tick_handle = None

    def _cancel_outcome_tick(self) -> None:
        if self._outcome_handle is not None:
            self._cancel_after(self._outcome_handle)
            self._outcome_handle = None

    def _clear_pending(self) -> None:
        self._cancel_outcome_tick()
        self._pending = None

    def _schedule_next_tick(self) -> None:
        prefs = self._state.prefs
        if prefs is None:
            return
        self._cancel_pending_tick()
        delay = max(0.0, prefs.interval_seconds)
        self._tick_handle = self._schedule_after(delay, self._on_gated_tick)

    def _schedule_outcome_tick(self) -> None:
        self._cancel_outcome_tick()
        self._outcome_handle = self._schedule_after(
            self._outcome_poll_seconds, self._on_outcome_tick
        )

    def _on_gated_tick(self) -> None:
        self._tick_handle = None
        if self._state.phase is not BatchPhase.RUNNING:
            return
        if self._pending is not None:
            return
        prefs = self._state.prefs
        if prefs is None:
            return
        decision = gate_decision(prefs, self._spooler)
        if isinstance(decision, WaitInterval):
            self._schedule_next_tick()
            return
        if isinstance(decision, SubmitNext):
            self._submit_next()
            return
        raise TypeError(f"Unexpected gate decision: {type(decision)!r}")

    def _submit_next(self) -> None:
        self._tick_handle = None
        if self._state.phase is not BatchPhase.RUNNING:
            return
        prefs = self._state.prefs
        submitter = self._submitter
        if prefs is None or submitter is None:
            return
        if self._pending is not None:
            return

        index = self._find_next_waiting(self._state.cursor)
        if index is None:
            self._finish_batch()
            return

        item = self._state.items[index]
        printing = replace(item, status=ItemStatus.PRINTING, failure_reason=None)
        self._state.items[index] = printing
        self._state.cursor = index + 1
        self._emit_all(
            [
                ItemStatusChanged(item.id, ItemStatus.PRINTING),
                ItemsChanged(),
                self._counts_event(),
            ]
        )

        before_ids = frozenset()
        if not prefs.dry_run:
            before_ids = frozenset(
                job.job_id for job in self._safe_list_jobs(prefs.selected_printer)
            )

        result = submitter.submit(SubmitRequest(item=printing, printer=prefs.selected_printer))
        if prefs.dry_run or isinstance(result, SubmitFailed):
            self._apply_result(index, printing, result)
            self._continue_after_item()
            return

        assert isinstance(result, SubmitOk)
        self._pending = _PendingOutcome(
            index=index,
            item_id=printing.id,
            before_ids=before_ids,
            document=printing.path.name,
            tracked_id=None,
            ever_seen=False,
            elapsed_seconds=0.0,
        )
        arm = getattr(self._list_jobs, "start_watch", None)
        if callable(arm):
            arm(printing.path.name)
        self._schedule_outcome_tick()

    def _on_outcome_tick(self) -> None:
        self._outcome_handle = None
        pending = self._pending
        if pending is None:
            return
        if self._state.phase is BatchPhase.PAUSED:
            return
        if self._state.phase is not BatchPhase.RUNNING:
            return
        prefs = self._state.prefs
        if prefs is None:
            return

        pending.elapsed_seconds += self._outcome_poll_seconds
        timed_out = pending.elapsed_seconds >= self._outcome_timeout_seconds
        jobs = self._safe_list_jobs(prefs.selected_printer)
        status = self._safe_printer_status(prefs.selected_printer)
        outcome = classify_job_outcome(
            jobs=jobs,
            printer_status=status,
            before_ids=pending.before_ids,
            tracked_id=pending.tracked_id,
            document=pending.document,
            ever_seen=pending.ever_seen,
            timed_out=timed_out,
        )
        if isinstance(outcome, JobPending):
            pending.tracked_id = outcome.tracked_id
            pending.ever_seen = outcome.ever_seen
            self._schedule_outcome_tick()
            return
        if isinstance(outcome, JobSucceeded):
            item = self._state.items[pending.index]
            self._pending = None
            self._apply_result(pending.index, item, SubmitOk())
            self._continue_after_item()
            return
        if isinstance(outcome, JobFailed):
            reason = outcome.reason
            if outcome.delete_job_id is not None:
                deleted = self._delete_job(prefs.selected_printer, outcome.delete_job_id)
                if not deleted:
                    reason = f"{reason}{REASON_DELETE_NOTE}"
            item = self._state.items[pending.index]
            self._pending = None
            self._apply_result(pending.index, item, SubmitFailed(reason))
            self._continue_after_item()
            return

    def _fail_pending_stopped(self) -> None:
        pending = self._pending
        self._cancel_outcome_tick()
        self._pending = None
        if pending is None:
            return
        if pending.index >= len(self._state.items):
            return
        item = self._state.items[pending.index]
        if item.id != pending.item_id:
            return
        # reduce(Stop) may already have moved PRINTING → WAITING; still record stopped.
        if item.status not in (ItemStatus.PRINTING, ItemStatus.WAITING):
            return
        printing = replace(item, status=ItemStatus.PRINTING, failure_reason=None)
        self._state.items[pending.index] = printing
        self._apply_result(pending.index, printing, SubmitFailed(REASON_STOPPED))

    def _apply_result(self, index: int, item: PrintItem, result: SubmitOk | SubmitFailed) -> None:
        final, self._ledger = apply_handoff(item, self._ledger, result)
        self._state.items[index] = final
        self._emit_all(
            [
                ItemStatusChanged(item.id, final.status, final.failure_reason),
                ItemsChanged(),
                self._counts_event(),
            ]
        )

    def _continue_after_item(self) -> None:
        if self._state.phase is not BatchPhase.RUNNING:
            return
        if self._find_next_waiting(self._state.cursor) is None:
            self._finish_batch()
            return
        self._schedule_next_tick()

    def _safe_list_jobs(self, printer: str | None) -> tuple[SpoolerJob, ...]:
        try:
            rows = self._list_jobs(printer)
        except Exception:
            return ()
        return tuple(rows)

    def _safe_printer_status(self, printer: str | None) -> int:
        try:
            return int(self._printer_status(printer))
        except Exception:
            return 0

    def _find_next_waiting(self, start: int) -> int | None:
        items = self._state.items
        for index in range(start, len(items)):
            if items[index].status is ItemStatus.WAITING:
                return index
        return None

    def _finish_batch(self) -> None:
        self._cancel_pending_tick()
        self._cancel_outcome_tick()
        self._pending = None
        if self._state.phase is BatchPhase.IDLE:
            return
        self._state.phase = BatchPhase.IDLE
        self._submitter = None
        self._emit_all([PhaseChanged(BatchPhase.IDLE), RunReported(self._ledger)])

    def _counts_event(self) -> CountsChanged:
        success, failed, waiting, printing = count_statuses(self._state.items)
        return CountsChanged(
            success=success,
            failed=failed,
            waiting=waiting,
            printing=printing,
        )


def _default_list_jobs(printer: str | None) -> tuple[SpoolerJob, ...]:
    observed = list_spooler_jobs(printer)
    if isinstance(observed, tuple):
        return observed
    return ()


def _default_printer_status(printer: str | None) -> int:
    observed = read_printer_status(printer)
    if isinstance(observed, int):
        return observed
    return 0
