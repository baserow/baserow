import json
from collections import defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from loguru import logger
from pydantic_ai import (
    AgentRunResultEvent,
    AgentStreamEvent,
    CustomEvent,
    RunContext,
    ToolReturn,
)
from pydantic_ai.messages import (
    BaseToolCallPart,
    DeferredToolRequestsEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    NativeToolCallPart,
    NativeToolReturnPart,
    PartEndEvent,
    PartStartEvent,
    ToolReturnPart,
)

from baserow.core.tools.errors import ToolError, ToolErrorCode
from baserow.core.utils import remove_unstorable_characters

from .constants import (
    MAX_STEP_ITEM_ERRORS,
    MAX_STEP_MESSAGE_LENGTH,
    ChatRunEventKind,
    ChatRunStepStatus,
)
from .tool_input import shorten_text
from .types import ChatRunStep, ChatRunWaitingCall

if TYPE_CHECKING:
    from .journal import ChatRunJournal


@dataclass(kw_only=True)
class ToolCallInputEvent(CustomEvent, ui=False):
    """
    More of a running call's display input, sent by the tool before it changes
    anything, so a stopped call still shows what it asked for.
    """

    input: dict[str, Any]


@dataclass(kw_only=True)
class ToolCallDiagnosticEvent(CustomEvent, ui=False):
    """A builder-only failure reason, kept outside the shared step journal."""

    message: str


@dataclass(kw_only=True)
class ToolFailureWithDiagnostic(ToolReturn):
    builder_message: str

    async def report(self, ctx: RunContext) -> ToolReturn:
        """Deliver the diagnosis separately from the result saved in model history."""

        await ctx.emit(ToolCallDiagnosticEvent(message=_message(self.builder_message)))
        return ToolReturn(self.return_value, metadata=self.metadata)


def tool_failure(error: ToolError, builder_message: str | None = None) -> ToolReturn:
    """Send the public failure to the model and the step, keeping diagnostics separate."""
    result = {"error": error.to_dict()}
    metadata = {"error_code": error.code}
    if builder_message:
        return ToolFailureWithDiagnostic(
            return_value=result, metadata=metadata, builder_message=builder_message
        )
    return ToolReturn(return_value=result, metadata=metadata)


def stop_running_steps(steps: list[ChatRunStep]) -> list[ChatRunStep]:
    """Mark calls with unknown completion as stopped without implying rollback.

    :param steps: The steps in call order.
    :return: Steps with none left running.
    """

    return [
        {**step, "status": ChatRunStepStatus.STOPPED}
        if step["status"] == ChatRunStepStatus.RUNNING
        else step
        for step in steps
    ]


def end_waiting_steps(
    steps: list[ChatRunStep],
    rejected_step_ids: Collection[str] = (),
    approved_step_ids: Collection[str] = (),
) -> list[ChatRunStep]:
    """
    End the held calls of a run that ended without resuming them. A rejected or
    undecided call never ran; an approved one may have, so only it is stopped.

    :param steps: The steps in call order.
    :param rejected_step_ids: The held calls the user rejected.
    :param approved_step_ids: The held calls the user approved.
    :return: Steps with none left waiting.
    """

    return [
        _end_waiting_step(step, rejected_step_ids, approved_step_ids)
        if step["status"] == ChatRunStepStatus.WAITING
        else step
        for step in steps
    ]


def _end_waiting_step(
    step: ChatRunStep,
    rejected_step_ids: Collection[str],
    approved_step_ids: Collection[str],
) -> ChatRunStep:
    """
    :param step: A held call.
    :param rejected_step_ids: The held calls the user rejected.
    :param approved_step_ids: The held calls the user approved.
    :return: The call, rejected, stopped or failed.
    """

    if step["id"] in rejected_step_ids:
        return {**step, "status": ChatRunStepStatus.REJECTED}
    if step["id"] in approved_step_ids:
        return {**step, "status": ChatRunStepStatus.STOPPED}
    return {
        **step,
        "status": ChatRunStepStatus.FAILED,
        "error_code": ToolErrorCode.NOT_RUN,
    }


def _display_data(value: Any) -> dict[str, Any]:
    """Copy JSON display data without letting metadata break a reply.

    :param value: A tool's display input or outcome facts.
    :return: A JSON-compatible dictionary, or an empty one.
    """

    if not isinstance(value, dict):
        return {}
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except Exception as exc:
        logger.error(
            "Tool step display data is not JSON serializable ({})", type(exc).__name__
        )
        return {}


@dataclass(frozen=True)
class _Ending:
    """How a tool call ended, as its step shows it."""

    status: ChatRunStepStatus
    facts: dict[str, Any] = field(default_factory=dict)
    error_code: ToolErrorCode | None = None
    error_message: str = ""
    item_errors: list[dict[str, Any]] = field(default_factory=list)


def _error_code(value: Any) -> ToolErrorCode:
    """
    Keep only error codes that are safe to show.

    :param value: The code a tool or its metadata reported.
    :return: The code, or ``failed`` when it is not a known one.
    """

    if isinstance(value, str) and value in ToolErrorCode:
        return ToolErrorCode(value)
    return ToolErrorCode.FAILED


def _message(value: Any) -> str:
    """
    Bound a message written for people.

    :param value: The message a tool reported.
    :return: The message, shortened when long, or empty when it isn't text.
    """

    if not isinstance(value, str):
        return ""
    return shorten_text(value, MAX_STEP_MESSAGE_LENGTH)


def _item_errors(content: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Copy what people may see of the failed items: never the model's hints.

    :param content: The tool result.
    :return: The first failed items that have a message, with their name or ID,
        code and message.
    """

    errors = content.get("errors")
    if not isinstance(errors, list):
        return []
    displayable = [
        error
        for error in errors
        if isinstance(error, dict) and _message(error.get("message")).strip()
    ]
    return [
        {
            "item": error.get("item"),
            "code": _error_code(error.get("code")).value,
            "message": _message(error.get("message")),
        }
        for error in displayable[:MAX_STEP_ITEM_ERRORS]
    ]


def _reports_native_failure(content: Any) -> bool:
    """Tell whether a provider-run tool failed while reporting the call itself as
    successful, as Anthropic does with error results and OpenAI with its status.

    :param content: The result the provider reported.
    :return: Whether it describes a failure.
    """

    if not isinstance(content, dict):
        return False
    result_type = content.get("type")
    return (
        "error_code" in content
        or (isinstance(result_type, str) and result_type.endswith("_error"))
        or content.get("status") == "failed"
    )


def _ended(
    part: ToolReturnPart | NativeToolReturnPart,
    held: bool = False,
    approved: bool = False,
) -> _Ending:
    """
    Read a tool outcome without confusing domain errors with success.

    :param part: The tool result or validation retry.
    :param held: Whether the call waited for the user's decision, so it keeps its
        card even when it changed nothing.
    :param approved: Whether the user approved the held call, so a denial is not
        theirs.
    :return: Its status, facts, and what people may see of its failures.
    """

    if part.outcome == "retried":
        return _Ending(ChatRunStepStatus.FAILED, error_code=ToolErrorCode.INVALID_INPUT)
    if part.outcome == "interrupted":
        return _Ending(ChatRunStepStatus.STOPPED)
    if part.outcome == "denied" and held and not approved:
        return _Ending(ChatRunStepStatus.REJECTED)
    if part.outcome == "denied":
        return _Ending(
            ChatRunStepStatus.FAILED, error_code=ToolErrorCode.PERMISSION_DENIED
        )
    if isinstance(part, NativeToolReturnPart):
        if (
            _reports_native_failure(part.content)
            or part.outcome != "success"
            or (isinstance(part.content, dict) and "error" in part.content)
        ):
            return _Ending(ChatRunStepStatus.FAILED, error_code=ToolErrorCode.FAILED)
        return _Ending(ChatRunStepStatus.DONE, facts=_display_data(part.metadata))
    content = part.content if isinstance(part.content, dict) else {}
    metadata = part.metadata if isinstance(part.metadata, dict) else {}
    error = content.get("error")
    if part.outcome != "success" or error is not None:
        error = error if isinstance(error, dict) else {}
        return _Ending(
            ChatRunStepStatus.FAILED,
            error_code=_error_code(error.get("code") or metadata.get("error_code")),
            error_message=_message(error.get("message")),
            item_errors=_item_errors(content),
        )
    if content.get("changed") is False and not held:
        return _Ending(ChatRunStepStatus.SKIPPED)
    return _Ending(
        ChatRunStepStatus.DONE,
        facts=_display_data(metadata.get("facts")),
        item_errors=_item_errors(content),
    )


class ChatRunSteps:
    """Collect ordered tool activity even when a run has no final model result."""

    def __init__(
        self,
        journal: "ChatRunJournal",
        describe_call: Callable[[str, dict[str, Any]], dict[str, Any] | None],
        saved_steps: Iterable[ChatRunStep] = (),
        held_step_ids: Mapping[str, str] = MappingProxyType({}),
        approved_ids: Iterable[str] = (),
    ) -> None:
        """
        :param journal: Receives a complete step whenever its state changes.
        :param describe_call: Maps a tool and arguments to safe presentation data, or
            to None for a call the run never offered, which then has no step. Calls
            the provider runs itself, such as web searches, are described the same
            way.
        :param saved_steps: The saved steps of a paused reply, in call order.
        :param held_step_ids: The step id of each held call, by its tool call id.
        :param approved_ids: The tool call ids the user approved.
        """

        self._journal = journal
        self._describe_call = describe_call
        self._steps: dict[str, ChatRunStep] = {step["id"]: step for step in saved_steps}
        self._held_step_ids: dict[str, str] = dict(held_step_ids)
        self._approved_ids = frozenset(approved_ids)
        self._resumed_step_ids: set[str] = set()
        self._pending: dict[str, deque[str]] = defaultdict(deque)
        self._not_run: set[str] = set()
        self._call_started = False

    def start(self) -> None:
        """Show a resumed reply's saved steps before any of its new activity."""

        for step in self._steps.values():
            self._journal.emit(ChatRunEventKind.STEP, step)

    def on_event(
        self, event: AgentStreamEvent | AgentRunResultEvent, *, waiting: bool = False
    ) -> None:
        """Start, hold and complete steps, ignoring unrelated model events.

        :param event: One event from the model run.
        :param waiting: Whether this new call is held for approval.
        """

        match event:
            case FunctionToolCallEvent(tool_call_id=tool_call_id, part=part):
                step_id = self._held_step_ids.pop(tool_call_id, None)
                if step_id is None:
                    self._start(
                        tool_call_id,
                        part,
                        invalid=event.args_valid is False,
                        waiting=waiting,
                    )
                else:
                    self._resume(tool_call_id, step_id, event.args_valid)
            case ToolCallInputEvent(tool_call_id=str() as tool_call_id):
                self._add_input(tool_call_id, event.input)
            case FunctionToolResultEvent(tool_call_id=tool_call_id, part=part):
                self._end(tool_call_id, part)
            # The provider runs these itself, so they only appear as parts of its
            # response.
            case PartStartEvent(part=NativeToolCallPart() as part):
                self._start(part.tool_call_id, part)
            case PartStartEvent(part=NativeToolReturnPart() as part):
                self._end(part.tool_call_id, part)
            case PartEndEvent(part=NativeToolCallPart() as part):
                self._describe_native_call(part)
            case DeferredToolRequestsEvent(requests=requests):
                for part in requests.approvals:
                    pending = self._pending.get(part.tool_call_id)
                    if pending:
                        step = self._steps[pending[-1]]
                        if step["status"] != ChatRunStepStatus.WAITING:
                            self._update({**step, "status": ChatRunStepStatus.WAITING})

    @property
    def started(self) -> bool:
        """
        Whether this run has called a tool, which a retry could then repeat. Saved
        steps of a paused reply don't count, but resuming its held calls does.
        """

        return self._call_started

    def _describe(
        self, part: BaseToolCallPart, invalid: bool = False
    ) -> dict[str, Any] | None:
        """Describe a call without letting a broken description break the reply.

        :param part: The tool call.
        :param invalid: Whether its arguments failed validation.
        :return: The safe presentation data, or None when the call has no step.
        """

        try:
            arguments = {} if invalid else part.args_as_dict()
            return self._describe_call(part.tool_name, arguments)
        except Exception as exc:
            logger.error("Could not describe tool call ({})", type(exc).__name__)
            return {}

    def _start(
        self,
        tool_call_id: str,
        part: BaseToolCallPart,
        invalid: bool = False,
        waiting: bool = False,
    ) -> None:
        """Add the step of a call the model made, unless it has none.

        :param tool_call_id: The call's id, which its result refers to.
        :param part: The tool call.
        :param invalid: Whether its arguments failed validation.
        :param waiting: Whether the call is held for approval.
        """

        self._call_started = True
        description = self._describe(part, invalid)
        if description is None:
            return
        status = ChatRunStepStatus.WAITING if waiting else ChatRunStepStatus.RUNNING
        if invalid:
            status = ChatRunStepStatus.FAILED
        step: ChatRunStep = {
            "id": str(uuid4()),
            "tool": part.tool_name,
            "status": status,
            "changes_data": description.get("changes_data") is True,
            "input": _display_data(description.get("input")) if not invalid else {},
            "facts": {},
        }
        if presentation_type := description.get("presentation_type"):
            step["presentation_type"] = presentation_type
        if invalid:
            step["error_code"] = ToolErrorCode.INVALID_INPUT
        if tool_call_id in self._not_run:
            step.update(
                status=ChatRunStepStatus.FAILED, error_code=ToolErrorCode.NOT_RUN
            )
        self._pending[tool_call_id].append(step["id"])
        self._update(step)

    def not_run(self, tool_call_id: str) -> None:
        """
        Fail a call that was refused before it started, so it isn't shown as a
        change that may have completed.

        :param tool_call_id: The refused call's id.
        """

        self._not_run.add(tool_call_id)
        pending = self._pending.get(tool_call_id)
        if pending:
            step = self._steps[pending.popleft()]
            if not pending:
                del self._pending[tool_call_id]
            self._update(
                {
                    **step,
                    "status": ChatRunStepStatus.FAILED,
                    "error_code": ToolErrorCode.NOT_RUN,
                }
            )

    def _resume(self, tool_call_id: str, step_id: str, args_valid: bool | None) -> None:
        """Continue the saved step of a held call the user decided.

        :param tool_call_id: The call's id, which its result refers to.
        :param step_id: The id of its saved step.
        :param args_valid: Whether pydantic-ai validated the call to run it.
        """

        self._call_started = True
        self._resumed_step_ids.add(step_id)
        # pydantic-ai doesn't validate a resumed call it won't run.
        if args_valid is not None:
            self._update({**self._steps[step_id], "status": ChatRunStepStatus.RUNNING})
        self._pending[tool_call_id].append(step_id)

    def add_failed(self, tool: str, step_input: dict[str, Any]) -> None:
        """Add a failed step that no call of its own reports, such as a search the
        reply could not offer.

        :param tool: The tool the step is about.
        :param step_input: Its safe display input.
        """

        self._update(
            {
                "id": str(uuid4()),
                "tool": tool,
                "status": ChatRunStepStatus.FAILED,
                "changes_data": False,
                "input": _display_data(step_input),
                "facts": {},
                "error_code": ToolErrorCode.FAILED,
            }
        )

    def _describe_native_call(self, part: NativeToolCallPart) -> None:
        """Add what a search looks for, which only arrives after the step started.

        :param part: The complete call.
        """

        pending = self._pending.get(part.tool_call_id)
        if pending:
            step = self._steps[pending[0]]
            step_input = _display_data((self._describe(part) or {}).get("input"))
            if step_input != step["input"]:
                self._update({**step, "input": step_input})

    def pending_step_id(self, tool_call_id: str) -> str | None:
        """The current step for a provider call ID, which may be reused."""

        pending = self._pending.get(tool_call_id)
        return pending[0] if pending else None

    def _add_input(self, tool_call_id: str, step_input: dict[str, Any]) -> None:
        """Add to the input of a call's open step, when it has one.

        :param tool_call_id: The call's id.
        :param step_input: The display input its tool sent.
        """

        if step_id := self.pending_step_id(tool_call_id):
            step = self._steps[step_id]
            self._update(
                {**step, "input": {**step["input"], **_display_data(step_input)}}
            )

    def _end(
        self,
        tool_call_id: str,
        part: ToolReturnPart | NativeToolReturnPart,
    ) -> None:
        """Complete the oldest open step of a call, when it has one.

        :param tool_call_id: The call's id.
        :param part: How the call ended.
        """

        pending = self._pending.get(tool_call_id)
        if not pending:
            return
        step = self._steps[pending.popleft()]
        if not pending:
            del self._pending[tool_call_id]
        held = step["id"] in self._resumed_step_ids
        self._resumed_step_ids.discard(step["id"])
        ending = _ended(part, held, held and tool_call_id in self._approved_ids)
        if ending.status == ChatRunStepStatus.DONE:
            self._journal.record_progress()
        updated = {**step, "status": ending.status, "facts": ending.facts}
        # An invalid call starts failed, and a result can still end it otherwise.
        updated.pop("error_code", None)
        if ending.error_code is not None:
            updated["error_code"] = ending.error_code
        if ending.error_message:
            updated["error_message"] = ending.error_message
        if ending.item_errors:
            updated["item_errors"] = ending.item_errors
        self._update(updated)

    def waiting_calls(self) -> list[ChatRunWaitingCall]:
        """
        :return: The calls held for approval, in call order.
        """

        call_ids = {
            step_id: call_id
            for call_id, step_ids in self._pending.items()
            for step_id in step_ids
        }
        return [
            ChatRunWaitingCall(call_ids[step["id"]], step["id"], step["tool"])
            for step in self._steps.values()
            if step["status"] == ChatRunStepStatus.WAITING and step["id"] in call_ids
        ]

    def finish(self) -> list[ChatRunStep]:
        """Finish activity once the model run ends.

        :return: Steps in call order, with unresolved calls marked stopped and held
            calls still waiting.
        """

        return stop_running_steps(list(self._steps.values()))

    def _update(self, step: ChatRunStep) -> None:
        """
        Keep and send a step, without text PostgreSQL can't store, so the live
        and the saved step match.

        :param step: The step's new state.
        """

        step = remove_unstorable_characters(step)
        self._steps[step["id"]] = step
        self._journal.emit(ChatRunEventKind.STEP, step)
