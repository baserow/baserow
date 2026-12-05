from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from django.contrib.auth.models import AbstractUser

from baserow.core.models import Workspace
from baserow.test_utils.fixtures import Fixtures
from baserow_enterprise.assistant.deps import AgentMode


@dataclass
class EvalScenario:
    user: AbstractUser
    workspace: Workspace
    ui_context: str | None  # UIContext.format() JSON, or None
    refs: dict[str, Any] = field(default_factory=dict)
    pre_state: dict[str, Any] = field(default_factory=dict)


ScenarioBuilder = Callable[[Fixtures], EvalScenario]


@dataclass
class EvalUsage:
    """Tokens of the main agent's requests in one run, without its sub-agents."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    largest_request_tokens: int = 0


@dataclass(frozen=True)
class ToolFault:
    """
    Makes a tool report a failure instead of running.

    :param tool: The tool name, or a pattern such as ``create_rows_in_table_*``.
        Separate alternatives with ``|`` when either tool can do the job.
    :param error: The error the model receives as the tool's result.
    :param on_call: Which matching call fails, counting from 1, or 0 for every
        call. A call the mode router handles is neither failed nor counted.
    """

    tool: str
    error: str
    on_call: int = 1


@dataclass
class EvalRunOutput:
    """What a case's run produced, over its prompt and every follow-up."""

    answer: str
    messages: list[dict]
    tool_calls: list[str]
    tool_error_count: int
    tool_error_hint: str
    sources: list[Any]
    request_count: int
    duration_s: float
    usage: EvalUsage = field(default_factory=EvalUsage)
    # One answer per user message; ``answer`` is the last of them.
    answers: list[str] = field(default_factory=list)


@dataclass
class CheckResult:
    name: str
    passed: bool
    hint: str = ""


@dataclass(frozen=True)
class EvalCase:
    id: str
    dataset: str
    prompt: str
    scenario: str
    checks: "CheckSuite"
    mode: AgentMode = AgentMode.DATABASE
    max_iters: int = 15
    max_tool_errors: int = 0
    requires_knowledge_base: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)
    reference_answer: str | None = None
    # Feature flags turned on while the case runs, such as one its tools need.
    feature_flags: tuple[str, ...] = ()
    # Later user messages in the same chat, each answered as production does.
    follow_ups: tuple[str, ...] = ()
    tool_faults: tuple[ToolFault, ...] = ()
    # What a judge must find true of the answers, added as a ``rubric`` check.
    rubric: str | None = None


CheckSuite = Callable[["EvalCase", EvalScenario, EvalRunOutput], list[CheckResult]]
