"""Live handle for one eval run: progress reporting and cooperative stopping.

The runner creates one per run and hands it to the executor, which reports
each finished case into it and polls ``stopping`` between cases. Stopping is
cooperative because the worker thread sits inside a blocking LLM call that
Python cannot interrupt: a stop takes effect at the next case boundary.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class RunControl:
    total: int = 0
    completed: int = 0
    input_tokens: int = 0
    max_input_tokens: int | None = None
    _stop: threading.Event = field(
        default_factory=threading.Event, compare=False, repr=False
    )

    def set_total(self, total: int) -> None:
        self.total = total

    def case_finished(self, input_tokens: int = 0) -> None:
        """
        :param input_tokens: The input tokens the finished case used. Reaching the
            run's budget stops the run at the next case.
        """

        self.completed += 1
        self.input_tokens += input_tokens
        if self.over_budget:
            self.stop()

    @property
    def over_budget(self) -> bool:
        return (
            self.max_input_tokens is not None
            and self.input_tokens >= self.max_input_tokens
        )

    def stop(self) -> None:
        self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()
