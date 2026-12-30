import asyncio
import json
import threading
from time import monotonic
from typing import Any, Callable

from django.db import connections

from asgiref.sync import sync_to_async
from loguru import logger

from baserow.core.utils import remove_unstorable_characters

from .buffer import ChatRunBuffer
from .constants import (
    FLUSH_INTERVAL_SECONDS,
    LEASE_RENEW_INTERVAL_SECONDS,
    RUN_INITIAL_SECONDS,
    RUN_MAX_SECONDS,
    RUN_PROGRESS_WINDOW_SECONDS,
    ChatRunEventKind,
    ChatRunStopReason,
)
from .handler import ChatRunHandler
from .models import ChatRun
from .telemetry import record_first_token, record_output_unavailable

PendingEvent = tuple[str, dict[str, Any]]
MAX_PENDING_BYTES = 1024 * 1024
MAX_PENDING_EVENTS = 1024


def coalesce_events(events: list[PendingEvent]) -> list[PendingEvent]:
    """
    Shrinks a batch before it is saved: only the latest progress is kept, and
    text deltas of one segment with nothing but that progress between them
    become one. Folding the result gives the same text as folding the input.

    :param events: The pending events, in order.
    :return: The events to save, in order.
    """

    last_progress = max(
        (
            index
            for index, (kind, _) in enumerate(events)
            if kind == ChatRunEventKind.PROGRESS
        ),
        default=None,
    )
    merged: list[PendingEvent] = []
    for index, (kind, data) in enumerate(events):
        if kind == ChatRunEventKind.PROGRESS and index != last_progress:
            continue
        previous_index = len(merged) - 1
        if (
            previous_index >= 0
            and merged[previous_index][0] == ChatRunEventKind.PROGRESS
        ):
            previous_index -= 1
        previous = merged[previous_index] if previous_index >= 0 else None
        if (
            kind == ChatRunEventKind.TEXT_DELTA
            and previous is not None
            and previous[0] == ChatRunEventKind.TEXT_DELTA
            and previous[1]["segment"] == data["segment"]
        ):
            merged[previous_index] = (
                ChatRunEventKind.TEXT_DELTA,
                {
                    **previous[1],
                    "text": previous[1]["text"] + data["text"],
                },
            )
            continue
        merged.append((kind, data))
    return merged


class ChatRunJournal:
    """Collect a Celery worker's output and poll its durable lease/Stop state.

    ``run_chat_run`` creates one journal in the Celery task's async loop and passes
    it to ``ChatRunType.execute``. The adapter calls ``emit_text``/``emit``; the
    runner's ``keep_flushing`` task calls ``flush`` to batch output through
    ``ChatRunBuffer.append``. Tool threads can emit through the same journal.

    A separate ``keep_alive`` task calls ``ChatRunHandler.renew_lease`` through a
    sync bridge and sets ``stop_requested`` for the adapter to observe. After
    saving the final outcome, the runner calls ``publish_finished``. HTTP followers
    read the buffer independently and never call the journal.

    Output failure disables this writer instead of retaining an unbounded retry
    queue or cancelling execution. The product adapter holds the computed answer
    for terminal persistence. A disabled writer never recreates a missing prefix.
    """

    def __init__(self, run: ChatRun, *, answer_variant: str | None = None) -> None:
        self.run = run
        self._answer_variant = answer_variant
        self._first_token_recorded = False
        self.buffer = ChatRunBuffer(run.id)
        self.stop_requested = threading.Event()
        self._stop_reason: ChatRunStopReason | None = None
        self._stopped = asyncio.Event()
        self._wake = asyncio.Event()
        self._flushed_at = float("-inf")
        self._flush_lock = asyncio.Lock()
        self._loop = asyncio.get_running_loop()
        self._loop_thread_id = threading.get_ident()
        self._pending: list[PendingEvent] = []
        self._pending_bytes = 0
        self._text = ""
        self._segment = 0
        self._text_variant = None
        self.output_unavailable = False
        self._invalidation_attempted = False
        self._thread_lock = threading.Lock()
        started = monotonic()
        self._deadline = started + RUN_INITIAL_SECONDS
        self._max_deadline = started + RUN_MAX_SECONDS
        # Also bound callbacks waiting to reach the loop from tool threads.
        self._thread_pending: list[tuple[Callable, tuple, int]] = []
        self._thread_bytes = 0
        self._thread_scheduled = False

    @property
    def stop_reason(self) -> ChatRunStopReason | None:
        return self._stop_reason

    def record_progress(self) -> None:
        """Report new answer text or completed work, even from a tool thread."""

        with self._thread_lock:
            now = monotonic()
            if self.stop_requested.is_set() or now >= self._deadline:
                return
            self._deadline = min(
                self._max_deadline,
                max(self._deadline, now + RUN_PROGRESS_WINDOW_SECONDS),
            )

    def _time_left(self) -> float:
        with self._thread_lock:
            return self._deadline - monotonic()

    async def watch_deadline(self) -> None:
        """Recheck only when the previous deadline arrives, even on a busy stream."""

        while (remaining := self._time_left()) > 0:
            await asyncio.sleep(remaining)
        self.request_stop(ChatRunStopReason.TIMEOUT)

    def emit(
        self,
        kind: str,
        data: dict[str, Any] | None = None,
        flush_now: bool = False,
    ) -> None:
        data = data or {}
        encoded = json.dumps(data, allow_nan=False)
        self._on_loop(
            self._add, kind, json.loads(encoded), flush_now, size=len(encoded.encode())
        )

    def emit_text(self, text: str, variant: str | None = None) -> None:
        text = remove_unstorable_characters(text)
        self._on_loop(self._add_text, text, variant, size=len(text.encode()))

    def request_stop(self, reason: ChatRunStopReason) -> None:
        if self._stop_reason is None:
            self._stop_reason = reason
            if reason == ChatRunStopReason.CANCELLED:
                self.emit(ChatRunEventKind.RUN_CANCEL_REQUESTED, flush_now=True)
        self.stop_requested.set()
        self._stopped.set()

    async def raise_if_stopping(self) -> None:
        """Renew the lease now, so no work starts after Stop or a lost lease."""

        if self._stop_reason is None:
            await self._renew_and_observe()
        if self._time_left() <= 0:
            self.request_stop(ChatRunStopReason.TIMEOUT)
        if self._stop_reason is not None:
            raise asyncio.CancelledError

    async def wait_for_stop(self) -> ChatRunStopReason:
        await self._stopped.wait()
        return self._stop_reason

    async def flush(self) -> None:
        async with self._flush_lock:
            if self.output_unavailable:
                await self._invalidate_output("buffer_limit")
                return
            if not self._pending:
                return
            batch = coalesce_events(self._pending)
            self._pending = []
            self._pending_bytes = 0
            try:
                await self.buffer.append(batch)
                self._flushed_at = self._loop.time()
            except Exception:
                # A timeout can mean the append committed. Never retry it, and
                # never append an incomplete suffix after an eviction/outage.
                self._disable_output()
                await self._invalidate_output("append_failed")
                logger.warning("Live output unavailable for chat run {}", self.run.id)
                return

            if not self._first_token_recorded and any(
                kind == ChatRunEventKind.TEXT_DELTA
                and data.get("text")
                and data.get("variant") == self._answer_variant
                for kind, data in batch
            ):
                self._first_token_recorded = True
                try:
                    record_first_token(self.run)
                except Exception:
                    logger.warning("Could not record chat run first-token timing.")

    async def _invalidate_output(self, reason: str) -> None:
        if not self._invalidation_attempted:
            self._invalidation_attempted = True
            try:
                record_output_unavailable(self.run, reason)
            except Exception:
                logger.warning("Could not record chat run output failure.")
            try:
                await self.buffer.invalidate()
            except Exception:
                # One bounded attempt, independent of lease/Stop. Followers also
                # handle read outages and check the durable outcome periodically.
                pass

    async def publish_finished(self, snapshot: dict[str, Any]) -> None:
        """Call only AFTER the final outcome and status transaction committed."""

        self.emit(ChatRunEventKind.RUN_FINISHED, snapshot)
        await self.flush()

    async def keep_flushing(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), FLUSH_INTERVAL_SECONDS)
            except TimeoutError:
                pass
            self._wake.clear()
            await self.flush()

    async def keep_alive(self) -> None:
        """Redis reads/appends do not hold or share the lease polling task."""

        while True:
            await asyncio.sleep(LEASE_RENEW_INTERVAL_SECONDS)
            if not await self._renew_and_observe():
                return

    async def _renew_and_observe(self) -> bool:
        """
        Renews the lease on a connection of its own and requests the stop it reports.
        A failed renewal is only logged: the next one retries it.

        :return: False once the lease is lost.
        """

        try:
            renewal = await sync_to_async(self._renew_lease, thread_sensitive=False)()
        except Exception as exc:
            logger.error(
                "Could not renew the lease of chat run {} ({})",
                self.run.id,
                type(exc).__name__,
            )
            return True
        if not renewal.alive:
            self.request_stop(ChatRunStopReason.LOST)
            return False
        if renewal.cancel_requested:
            self.request_stop(ChatRunStopReason.CANCELLED)
        return True

    def _renew_lease(self):
        try:
            return ChatRunHandler().renew_lease(self.run.id)
        finally:
            connections.close_all()

    def _disable_output(self) -> None:
        self.output_unavailable = True
        self._pending.clear()
        self._pending_bytes = 0
        # Product state lives in the adapter, not in this failed delta writer.
        self._text = ""

    def _on_loop(self, callback: Callable, *args: Any, size: int) -> None:
        if self.output_unavailable:
            return
        if threading.get_ident() == self._loop_thread_id:
            callback(*args)
            return
        with self._thread_lock:
            if (
                len(self._thread_pending) >= MAX_PENDING_EVENTS
                or self._thread_bytes + size > MAX_PENDING_BYTES
            ):
                self._thread_pending.clear()
                self._thread_bytes = 0
                self.output_unavailable = True
                self._loop.call_soon_threadsafe(self._disable_output)
                return
            self._thread_pending.append((callback, args, size))
            self._thread_bytes += size
            if not self._thread_scheduled:
                self._thread_scheduled = True
                self._loop.call_soon_threadsafe(self._drain_threads)

    def _drain_threads(self) -> None:
        with self._thread_lock:
            pending = self._thread_pending
            self._thread_pending = []
            self._thread_bytes = 0
            self._thread_scheduled = False
        for callback, args, _ in pending:
            if self.output_unavailable:
                break
            callback(*args)

    def _add(self, kind: str, data: dict[str, Any], flush_now: bool = False) -> None:
        size = len(json.dumps(data, allow_nan=False).encode()) + len(kind)
        if (
            len(self._pending) >= MAX_PENDING_EVENTS
            or self._pending_bytes + size > MAX_PENDING_BYTES
        ):
            self._disable_output()
            return
        self._pending.append((kind, data))
        self._pending_bytes += size
        # Output after a quiet moment goes out at once; the rest waits for the timer.
        if flush_now or (
            not self._flush_lock.locked()
            and self._loop.time() - self._flushed_at >= FLUSH_INTERVAL_SECONDS
        ):
            self._wake.set()

    def _add_text(self, text: str, variant: str | None = None) -> None:
        extra = {"variant": variant} if variant is not None else {}
        if variant == self._text_variant and text.startswith(self._text):
            delta = text[len(self._text) :]
            if delta:
                self._add(
                    ChatRunEventKind.TEXT_DELTA,
                    {"segment": self._segment, "text": delta, **extra},
                )
        else:
            self._segment += 1
            self._add(
                ChatRunEventKind.TEXT_DELTA,
                {"segment": self._segment, "text": text, **extra},
            )
        if not self.output_unavailable:
            self._text = text
            self._text_variant = variant
