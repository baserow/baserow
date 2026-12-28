"""Eval run engine: build a scenario, run ``main_agent``, execute checks."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from fnmatch import fnmatchcase
from types import ModuleType
from typing import Any, TypeVar

from django.conf import settings
from django.test import override_settings

from pydantic_ai import Agent, RunContext
from pydantic_ai._utils import run_until_complete  # noqa: PLC2701
from pydantic_ai.capabilities import Hooks
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    is_retry,
)
from pydantic_ai.models import Model
from pydantic_ai.run import AgentRunResult
from pydantic_ai.tool_manager import ToolManager
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import UsageLimits

from baserow.core.generative_ai.lifecycle import run_agent_with_model
from baserow_enterprise.assistant.agents import main_agent
from baserow_enterprise.assistant.assistant import build_agent_run_context
from baserow_enterprise.assistant.deps import ToolHelpers, bind_tool_helpers
from baserow_enterprise.assistant.evals.judge import judge_rubric
from baserow_enterprise.assistant.evals.registry import get_scenario, load_all
from baserow_enterprise.assistant.evals.scenarios import EvalFixtures, make_fixtures
from baserow_enterprise.assistant.evals.types import (
    CheckResult,
    EvalCase,
    EvalRunOutput,
    EvalScenario,
    EvalUsage,
    ToolFault,
)
from baserow_enterprise.assistant.history import prepare_history
from baserow_enterprise.assistant.model_profiles import (
    ORCHESTRATOR,
    ResolvedAssistantModelProfile,
    resolve_assistant_model,
)
from baserow_enterprise.assistant.onboarding import onboarding_suggestions_agent
from baserow_enterprise.assistant.tool_executor import ShieldedToolset, ToolExecutor
from baserow_enterprise.assistant.tools.automation import agents as automation_agents
from baserow_enterprise.assistant.tools.builder import agents as builder_agents
from baserow_enterprise.assistant.tools.database import agents as database_agents
from baserow_enterprise.assistant.tools.database.agents import formula_generation_agent
from baserow_enterprise.assistant.tools.routing import (
    MODE_ROUTER_METADATA_KEY,
    is_mode_redirect,
)
from baserow_enterprise.assistant.tools.search_user_docs.tools import search_docs_agent

# Prompts bound into Agent singletons at import time: swapped via Agent.override.
PROMPT_AGENT_TARGETS: dict[str, Agent] = {
    "kuma-system-prompt": main_agent,
    "kuma-database-formula-agent": formula_generation_agent,
    "kuma-search-docs-agent": search_docs_agent,
    "kuma-onboarding-suggestions-agent": onboarding_suggestions_agent,
}

# Prompts read from their consumer module at call time: swapped by attribute patch.
PROMPT_ATTR_TARGETS: dict[str, tuple[ModuleType, str]] = {
    "kuma-database-sample-rows-agent": (
        database_agents,
        "SAMPLE_ROW_AGENT_INSTRUCTIONS",
    ),
    "kuma-builder-formula-agent": (builder_agents, "BUILDER_FORMULA_PROMPT"),
    "kuma-automation-formula-agent": (automation_agents, "GENERATE_FORMULA_PROMPT"),
}


@contextmanager
def _patched_module_attr(module: ModuleType, attr: str, value: str) -> Iterator[None]:
    previous = getattr(module, attr)
    setattr(module, attr, value)
    try:
        yield
    finally:
        # A stuck thread still reads module globals. Keep its prompts stable
        # until the process is restarted; no further cases may run meanwhile.
        if _cleanup_error is None:
            setattr(module, attr, previous)


@contextmanager
def override_assistant_prompts(prompt_texts: dict[str, str]) -> Iterator[None]:
    """Scoped prompt swaps for an eval run (single-worker only).

    Agent-singleton prompts keep their dynamic ``@instructions`` functions:
    only the static string entries are replaced.
    """

    ensure_worker_safe()
    with ExitStack() as stack:
        for name, text in prompt_texts.items():
            agent = PROMPT_AGENT_TARGETS.get(name)
            if agent is not None:
                instructions = [
                    text if isinstance(entry.instruction, str) else entry.instruction
                    for entry in agent._instructions
                ]
                stack.enter_context(agent.override(instructions=instructions))
            elif name in PROMPT_ATTR_TARGETS:
                module, attr = PROMPT_ATTR_TARGETS[name]
                stack.enter_context(_patched_module_attr(module, attr, text))
            else:
                raise ValueError(f"Unknown assistant prompt '{name}'")
        yield


def format_message_history(result: Any) -> list[dict]:
    """
    Format the full message history from an agent run for inspection.

    Returns a list of dicts with structured info about each message:
    - role: system/user/assistant/tool
    - type: the pydantic-ai message class name
    - content: text content (if any)
    - tool_calls: list of tool call info (if any)
    - tool_name: name of tool that returned this result (for tool results)
    - outcome: the SDK outcome for a tool return
    - timestamp: message timestamp (if available)
    """
    messages = getattr(result, "all_messages", lambda: [])() or []
    formatted = []

    for msg in messages:
        if isinstance(msg, ModelRequest):
            for part in msg.parts:
                part_type = type(part).__name__
                entry = {"role": "user", "type": part_type}

                if hasattr(part, "content"):
                    entry["content"] = part.content
                if hasattr(part, "tool_name"):
                    entry["tool_name"] = part.tool_name
                if hasattr(part, "tool_call_id"):
                    entry["tool_call_id"] = part.tool_call_id
                if hasattr(part, "timestamp"):
                    entry["timestamp"] = str(part.timestamp)
                if isinstance(part, ToolReturnPart):
                    entry["outcome"] = part.outcome

                formatted.append(entry)

        elif isinstance(msg, ModelResponse):
            for part in msg.parts:
                part_type = type(part).__name__
                entry = {"role": "assistant", "type": part_type}

                if hasattr(part, "content"):
                    entry["content"] = part.content
                if hasattr(part, "tool_name"):
                    entry["tool_name"] = part.tool_name
                if hasattr(part, "tool_call_id"):
                    entry["tool_call_id"] = part.tool_call_id
                if hasattr(part, "args"):
                    # Tool call arguments
                    args = part.args
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except (json.JSONDecodeError, TypeError):
                            pass
                    entry["args"] = args

                formatted.append(entry)

    return formatted


def get_tool_call_sequence(result: Any) -> list[str]:
    """
    Return the ordered list of tool names called during an agent run.

    Extracts assistant-side tool call entries from the message history,
    preserving chronological order.
    """

    history = format_message_history(result)
    return [
        e["tool_name"]
        for e in history
        if e["role"] == "assistant" and "tool_name" in e and "args" in e
    ]


def count_tool_errors(result: Any) -> tuple[int, str]:
    """
    Count tool validation errors in the agent result.

    Inspects the pydantic-ai message history for retry feedback and retried tool calls,
    which indicate the LLM sent invalid arguments that failed pydantic
    validation. Unknown-tool exploration, calls refused until tool search reveals
    the tool, and mode-switch redirects are excluded: the model recovers from
    each without a failed tool execution.

    Returns ``(error_count, hint)`` suitable for a ``CheckResult`` hint.
    """
    if result is None:
        return 0, ""

    messages = getattr(result, "all_messages", lambda: [])() or []
    retry_errors = []
    for msg in messages:
        if isinstance(msg, ModelRequest):
            for part in msg.parts:
                if is_retry(part):
                    if part.retry is not None and part.retry.cause in {
                        "unknown_tool",
                        "unavailable_tool",
                        "no_output",
                    }:
                        continue
                    if is_mode_redirect(part.content):
                        continue
                    retry_errors.append(
                        {
                            "tool_name": getattr(part, "tool_name", None),
                            "content": str(part.content),
                        }
                    )
    hint = "\n".join(f"  - {e['tool_name']}: {e['content']}" for e in retry_errors)
    return len(retry_errors), hint


def get_usage(result: Any) -> EvalUsage:
    """
    :param result: The finished run of the main agent for one message.
    :return: The run's token totals and the input size of its largest request.
    """

    usage = result.usage
    return EvalUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        cache_write_tokens=usage.cache_write_tokens,
        largest_request_tokens=max(
            (
                message.usage.input_tokens
                for message in result.new_messages()
                if isinstance(message, ModelResponse)
            ),
            default=0,
        ),
    )


def executed_tool_calls(output: EvalRunOutput, name: str) -> list[dict]:
    """
    Return the calls to a tool that the mode router did not send back.

    An incomplete call to a tool owned by another mode is answered with a
    re-call redirect instead of running. Scoring that call reads the model's
    first guess instead of the arguments that ran.

    :param output: The recorded run output.
    :param name: The tool function name.
    :return: The surviving assistant call entries, in call order.
    """

    redirected = {
        entry.get("tool_call_id")
        for entry in output.messages
        if entry["role"] == "user" and is_mode_redirect(entry.get("content"))
    }
    return [
        entry
        for entry in output.messages
        if entry["role"] == "assistant"
        and entry.get("tool_name") == name
        and "args" in entry
        and entry.get("tool_call_id") not in redirected
    ]


def tool_called(output: EvalRunOutput, name: str) -> int:
    """Return how many times *name* was called during the run."""

    return output.tool_calls.count(name)


def tool_call_order_ok(output: EvalRunOutput, names: list[str]) -> bool:
    """Check that tools were called in the given relative order.

    For each consecutive pair (A, B) in *names*, the **last** call to A must
    come before the **first** call to B, so all A work finishes before any B
    work begins.
    """

    sequence = output.tool_calls
    for name_a, name_b in zip(names, names[1:]):
        indices_a = [i for i, n in enumerate(sequence) if n == name_a]
        indices_b = [i for i, n in enumerate(sequence) if n == name_b]
        if not indices_a or not indices_b or indices_a[-1] >= indices_b[0]:
            return False
    return True


DEFAULT_CASE_TIMEOUT_S = 120
TOOL_CLEANUP_TIMEOUT_S = 5


def get_case_timeout_s() -> float:
    """Wall-clock budget for one case; the slowest baseline case takes 17s."""

    # Blank, not just missing: compose always defines the key.
    raw = os.environ.get("BASEROW_EVAL_CASE_TIMEOUT", "").strip()
    return float(raw) if raw else float(DEFAULT_CASE_TIMEOUT_S)


class EvalCaseTimeout(Exception):
    """A case outran its budget and its cancelled tools have finished."""


class EvalCaseModelError(Exception):
    """A known model failure from the agent run, rather than setup or checks."""

    def __init__(self, error: UsageLimitExceeded | UnexpectedModelBehavior):
        self.error = error
        super().__init__(str(error))


class EvalCaseCleanupError(RuntimeError):
    """A tool outlived bounded cleanup; the eval process must be restarted."""


_cleanup_error: str | None = None


def ensure_worker_safe() -> None:
    """Reject subsequent work before changing prompts or creating fixtures."""

    if _cleanup_error is not None:
        raise EvalCaseCleanupError(_cleanup_error)


_Result = TypeVar("_Result")


async def _run_with_timeout(
    coro: Coroutine[Any, Any, _Result],
    timeout_s: float,
    helpers: ToolHelpers,
    executor: ToolExecutor,
) -> _Result:
    task = asyncio.create_task(coro)
    cleanup_deadline = None
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout_s)
    except BaseException:
        # Signal checkpoints before task cancellation starts unwinding clients.
        helpers.cancel()
        task.cancel()
        cleanup_deadline = time.monotonic() + TOOL_CLEANUP_TIMEOUT_S
        done, _ = await asyncio.wait({task}, timeout=TOOL_CLEANUP_TIMEOUT_S)
        if not done:
            # Retrieve any eventual failure without waiting indefinitely for
            # cancellation-resistant async tools or client cleanup.
            task.add_done_callback(
                lambda finished: None if finished.cancelled() else finished.exception()
            )
            raise EvalCaseCleanupError("Agent cancellation did not finish")
        if not task.cancelled():
            task.exception()
        raise
    finally:
        remaining = (
            max(0, cleanup_deadline - time.monotonic())
            if cleanup_deadline is not None
            else TOOL_CLEANUP_TIMEOUT_S
        )
        try:
            await asyncio.wait_for(executor.drain(), remaining)
        except TimeoutError as exc:
            raise EvalCaseCleanupError("Synchronous tools did not finish") from exc


def run_case(
    case: EvalCase, model: str | Model
) -> tuple[EvalRunOutput, list[CheckResult]]:
    """Build the scenario, run ``main_agent``, and execute the case's checks.

    Keeps the scenario's data and persists no chat — the eval DB is disposable.
    Only an instance-wide licence the scenario added is removed again.
    Raises ``EvalCaseTimeout`` after cancellation and bounded tool cleanup.
    If a tool cannot finish, ``EvalCaseCleanupError`` blocks further cases
    until the eval process is restarted, preserving shared prompt state.
    """

    ensure_worker_safe()
    load_all()
    fixtures = make_fixtures()
    flags = [*settings.FEATURE_FLAGS, *case.feature_flags]
    try:
        with override_settings(FEATURE_FLAGS=flags):
            return _run_scenario(case, model, fixtures)
    finally:
        fixtures.remove_added_licence()


@dataclass
class _Transcript:
    """Every message of a case's runs, read by the helpers above like one result."""

    messages: list[ModelMessage]

    def all_messages(self) -> list[ModelMessage]:
        return self.messages


class _ToolFaults:
    """Delivers a case's tool faults and remembers which ones the model received."""

    def __init__(self, faults: tuple[ToolFault, ...]) -> None:
        self._faults = faults
        self._calls = [0] * len(faults)
        self._delivered = [False] * len(faults)

    async def execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: dict[str, Any],
        handler: Callable[[dict[str, Any]], Awaitable[Any]],
    ) -> Any:
        """
        :param ctx: The run context.
        :param call: The tool call the model made.
        :param tool_def: The definition of the called tool.
        :param args: The validated arguments.
        :param handler: Runs the real tool.
        :return: A fault's error when one applies to this call, shaped like the
            failures the tools report themselves, otherwise the tool's result.
        """

        if (tool_def.metadata or {}).get(MODE_ROUTER_METADATA_KEY) is None:
            for index, fault in enumerate(self._faults):
                patterns = fault.tool.split("|")
                if not any(fnmatchcase(call.tool_name, p) for p in patterns):
                    continue
                self._calls[index] += 1
                if fault.on_call in (0, self._calls[index]):
                    self._delivered[index] = True
                    return {"error": fault.error}
        return await handler(args)

    def check(self) -> CheckResult:
        """
        :return: Whether every fault failed a call. A fault that never did means
            the case measured nothing about it.
        """

        missed = [
            fault.tool
            for fault, delivered in zip(self._faults, self._delivered)
            if not delivered
        ]
        return CheckResult(
            name="tool_faults_delivered",
            passed=not missed,
            hint=f"Never failed: {', '.join(missed)}" if missed else "",
        )


def _add_usage(total: EvalUsage, usage: EvalUsage) -> EvalUsage:
    return EvalUsage(
        input_tokens=total.input_tokens + usage.input_tokens,
        output_tokens=total.output_tokens + usage.output_tokens,
        cache_read_tokens=total.cache_read_tokens + usage.cache_read_tokens,
        cache_write_tokens=total.cache_write_tokens + usage.cache_write_tokens,
        largest_request_tokens=max(
            total.largest_request_tokens, usage.largest_request_tokens
        ),
    )


def _run_message(
    case: EvalCase,
    scenario: EvalScenario,
    model: str | Model,
    model_profile: ResolvedAssistantModelProfile,
    prompt: str,
    history: bytes | None,
    faults: _ToolFaults | None,
) -> tuple[AgentRunResult[str], list[Any]]:
    """
    Answer one user message as production does: with run dependencies of its own
    and the chat's earlier messages compacted.

    :param case: The case being run.
    :param scenario: The case's scenario.
    :param model: The model string, or a model to run on as it is.
    :param model_profile: The model profile resolved for the case.
    :param prompt: The user message.
    :param history: The chat's saved history, or None for its first message.
    :param faults: The case's tool faults, if it has any.
    :return: The agent's run result and the sources its answer cites.
    :raises EvalCaseTimeout: If the message outran the case timeout.
    :raises EvalCaseModelError: If the model failed in a known way.
    :raises EvalCaseCleanupError: If a tool didn't finish after cancellation.
    """

    global _cleanup_error

    tool_helpers = ToolHelpers(
        lambda x: None, lambda x: None, model_profile=model_profile
    )
    ctx = build_agent_run_context(
        scenario.user,
        scenario.workspace,
        tool_helpers,
        model=None if isinstance(model, str) else model,
    )
    ctx.deps.mode = case.mode
    ctx.deps.tool_helpers.request_context["ui_context"] = scenario.ui_context
    run_kwargs: dict[str, Any] = {}
    if history is not None:
        run_kwargs["message_history"], ctx.deps.verified_tool_outcomes = (
            prepare_history(history)
        )
    if faults is not None:
        run_kwargs["capabilities"] = [Hooks(tool_execute=faults.execute)]

    timeout_s = get_case_timeout_s()
    executor = ToolExecutor()
    try:
        # Match production when a model batches dependent tool calls.
        with (
            bind_tool_helpers(tool_helpers),
            Agent.using_thread_executor(executor),
            ToolManager.parallel_execution_mode("sequential"),
        ):
            result = run_until_complete(
                _run_with_timeout(
                    run_agent_with_model(
                        main_agent,
                        prompt,
                        deps=ctx.deps,
                        model=ctx.model,
                        model_settings=model_profile.get_settings(ORCHESTRATOR),
                        usage_limits=UsageLimits(request_limit=case.max_iters),
                        toolsets=[ShieldedToolset(ctx.toolset, executor)],
                        **run_kwargs,
                    ),
                    timeout_s,
                    tool_helpers,
                    executor,
                )
            )
    except EvalCaseCleanupError as exc:
        _cleanup_error = (
            f"{case.id}: cleanup did not finish within {TOOL_CLEANUP_TIMEOUT_S:g}s "
            "after cancellation. Restart the eval runner before running more cases."
        )
        raise EvalCaseCleanupError(_cleanup_error) from exc
    except (TimeoutError, asyncio.CancelledError) as exc:
        raise EvalCaseTimeout(
            f"{case.id} exceeded {timeout_s:g}s and was cancelled"
        ) from exc
    except (UsageLimitExceeded, UnexpectedModelBehavior) as exc:
        raise EvalCaseModelError(exc) from exc
    return result, list(ctx.deps.sources)


def _run_scenario(
    case: EvalCase, model: str | Model, fixtures: EvalFixtures
) -> tuple[EvalRunOutput, list[CheckResult]]:
    scenario = get_scenario(case.scenario)(fixtures)
    model_profile = resolve_assistant_model(
        workspace=scenario.workspace,
        model=model if isinstance(model, str) else model.model_name,
    )
    faults = _ToolFaults(case.tool_faults) if case.tool_faults else None

    messages: list[ModelMessage] = []
    answers: list[str] = []
    sources: list[Any] = []
    usage = EvalUsage()
    request_count = 0
    result = None
    start = time.monotonic()
    for prompt in (case.prompt, *case.follow_ups):
        history = None if result is None else result.all_messages_json()
        result, message_sources = _run_message(
            case, scenario, model, model_profile, prompt, history, faults
        )
        messages += result.new_messages()
        answers.append(result.output)
        sources += message_sources
        usage = _add_usage(usage, get_usage(result))
        request_count += result.usage.requests
    duration_s = time.monotonic() - start

    transcript = _Transcript(messages)
    tool_error_count, tool_error_hint = count_tool_errors(transcript)
    output = EvalRunOutput(
        answer=answers[-1],
        messages=format_message_history(transcript),
        tool_calls=get_tool_call_sequence(transcript),
        tool_error_count=tool_error_count,
        tool_error_hint=tool_error_hint,
        sources=sources,
        request_count=request_count,
        duration_s=duration_s,
        usage=usage,
        answers=answers,
    )

    budget_check = CheckResult(
        name="tool_errors_within_budget",
        passed=tool_error_count <= case.max_tool_errors,
        hint=tool_error_hint,
    )
    checks = [budget_check, *case.checks(case, scenario, output)]
    if faults is not None:
        checks.append(faults.check())
    if case.rubric is not None:
        verdict = judge_rubric(output.messages, case.rubric)
        checks.append(
            CheckResult(name="rubric", passed=verdict.passed, hint=verdict.explanation)
        )
    return output, checks
