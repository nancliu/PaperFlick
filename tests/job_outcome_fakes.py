"""Test doubles for live Job Outcome watches."""

from __future__ import annotations

from paperflick.core.job_outcome import SpoolerJob

_JOB_PRINTING = 0x00000010


class AutoCompleteJobs:
    """Serve pre-submit empties and appear/leave pairs for successful handoffs.

    Engine-failure handoffs still take a pre-submit snapshot; those empties are
    queued and discarded when the next successful watch starts, so mixed
    success/failure batches stay deterministic.
    """

    def __init__(self) -> None:
        self._unused_befores = 0
        self._watch_step = 0
        self._next_id = 1
        self._watching = False
        self._document = "job"

    def __call__(self, _printer: str | None) -> tuple[SpoolerJob, ...]:
        if not self._watching:
            self._unused_befores += 1
            return ()
        if self._watch_step == 0:
            job = SpoolerJob(
                job_id=self._next_id,
                document=self._document,
                status=_JOB_PRINTING,
            )
            self._next_id += 1
            self._watch_step = 1
            return (job,)
        self._watch_step = 0
        self._watching = False
        return ()

    def start_watch(self, document: str = "job") -> None:
        """Mark outcome polls; drop one abandoned pre-submit empty."""
        if self._unused_befores > 0:
            self._unused_befores -= 1
        self._document = document
        self._watching = True
        self._watch_step = 0


def settle_live_outcome(clock: object, rounds: int = 2) -> None:
    """Advance the manual clock through one Job Outcome appear/leave cycle."""
    advance = getattr(clock, "advance")
    for _ in range(rounds):
        assert advance()
