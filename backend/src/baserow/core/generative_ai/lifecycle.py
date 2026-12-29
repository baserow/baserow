import asyncio
import time
from typing import Any

from asgiref.sync import async_to_sync

from baserow.core.task_limits import task_checkpoint


async def run_agent_with_model(
    agent: Any,
    prompt: Any,
    *,
    model: Any,
    timeout_seconds: float | None = None,
    task_deadline: float | None = None,
    **run_kwargs: Any,
) -> Any:
    """Run an agent with a managed model client and an optional overall deadline.

    :param timeout_seconds: Wall-clock budget including provider retries, or None.
    :param task_deadline: Monotonic limit passed from the caller's thread.
    """

    async with model:
        if task_deadline is not None:
            remaining = task_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("The task deadline has passed.")
            timeout_seconds = (
                remaining
                if timeout_seconds is None
                else min(remaining, timeout_seconds)
            )
        deadline = asyncio.timeout(timeout_seconds)
        try:
            async with deadline:
                return await agent.run(prompt, model=model, **run_kwargs)
        except TimeoutError as exc:
            if deadline.expired():
                raise TimeoutError(
                    f"The AI request timed out after {timeout_seconds:g} seconds."
                ) from exc
            raise


def run_agent_sync_with_model(
    agent: Any,
    prompt: Any,
    *,
    model: Any,
    **run_kwargs: Any,
) -> Any:
    """
    Synchronous bridge for :func:`run_agent_with_model` using one event loop. The
    run ends at the deadline of the task bound to the calling thread, if any.
    """

    return async_to_sync(run_agent_with_model)(
        agent,
        prompt,
        model=model,
        # The event loop runs in another thread, where the task isn't bound.
        task_deadline=task_checkpoint(),
        **run_kwargs,
    )
