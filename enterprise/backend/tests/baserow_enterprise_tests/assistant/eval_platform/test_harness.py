import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.db import OperationalError

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import (
    ModelHTTPError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
    UserError,
)
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryInfo,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    is_retry,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage

from baserow.contrib.agent.models import AgentApplication
from baserow.core.ai_provider.constants import (
    AI_PROVIDER_FEATURE_KUMA,
    AI_PROVIDER_FEATURE_MODE_MODEL,
)
from baserow.core.ai_provider.handler import AIProviderHandler
from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow_enterprise.assistant.agents import main_agent
from baserow_enterprise.assistant.assistant import build_agent_run_context
from baserow_enterprise.assistant.deps import AgentMode, AssistantDeps, ToolHelpers
from baserow_enterprise.assistant.evals import harness, registry
from baserow_enterprise.assistant.evals.harness import (
    PROMPT_AGENT_TARGETS,
    PROMPT_ATTR_TARGETS,
    EvalCaseCleanupError,
    EvalCaseModelError,
    EvalCaseTimeout,
    count_tool_errors,
    executed_tool_calls,
    get_case_timeout_s,
    override_assistant_prompts,
    run_case,
)
from baserow_enterprise.assistant.evals.judge import RubricVerdict
from baserow_enterprise.assistant.evals.prompt_sync import SYNCED_PROMPTS
from baserow_enterprise.assistant.evals.scenarios import make_fixtures
from baserow_enterprise.assistant.evals.types import (
    CheckResult,
    EvalCase,
    EvalRunOutput,
    EvalScenario,
    ToolFault,
)
from baserow_enterprise.assistant.model_profiles import (
    ORCHESTRATOR,
    ResolvedAssistantModelProfile,
    get_model_settings,
    resolve_assistant_model,
)
from baserow_enterprise.assistant.retrying_model import RetryingModel
from baserow_enterprise.assistant.tools.registries import assistant_tool_registry
from baserow_enterprise.assistant.tools.routing import (
    MODE_ROUTER_METADATA_KEY,
    ModeAwareToolset,
    mode_redirect_message,
)
from baserow_enterprise.assistant.tools.toolset import InlineRefsToolset
from baserow_enterprise.features import RBAC
from baserow_enterprise_tests.enterprise_fixtures import EnterpriseFixtures
from baserow_premium.license.handler import LicenseHandler
from baserow_premium.license.models import License


@pytest.mark.django_db
def test_harness_runs_batched_tool_calls_in_production_order(data_fixture, monkeypatch):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    registry.register_scenario("sequential-tools")(
        lambda _: EvalScenario(user=user, workspace=workspace, ui_context=None)
    )
    events = []
    state = {"ready": False}
    agent = Agent()

    @agent.tool_plain
    async def prepare_resource():
        events.append("prepare started")
        await asyncio.sleep(0)
        state["ready"] = True
        events.append("prepare finished")
        return "ready"

    @agent.tool_plain
    async def use_resource():
        events.append("use resource")
        return state["ready"]

    requests = 0

    def model_function(messages, info):
        nonlocal requests
        requests += 1
        if requests == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart("prepare_resource", {}, tool_call_id="prepare"),
                    ToolCallPart("use_resource", {}, tool_call_id="use"),
                ]
            )
        return ModelResponse(parts=[TextPart("Finished")])

    monkeypatch.setattr("baserow_enterprise.assistant.evals.harness.main_agent", agent)
    case = EvalCase(
        id="harness/sequential-tools",
        dataset="harness-test",
        prompt="Prepare the resource, then use it.",
        scenario="sequential-tools",
        checks=lambda case, scenario, output: [],
    )
    output, checks = run_case(case, FunctionModel(model_function))

    assert events == ["prepare started", "prepare finished", "use resource"]
    assert output.tool_calls == ["prepare_resource", "use_resource"]
    assert output.tool_error_count == 0
    assert all(check.passed for check in checks)
    # Two requests: the second resends the first one's messages plus the tool results.
    assert 0 < output.usage.largest_request_tokens < output.usage.input_tokens
    assert output.usage.output_tokens > 0


@pytest.mark.django_db
def test_follow_ups_continue_the_chat_with_earlier_tool_calls_compacted(
    data_fixture, monkeypatch
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    registry.register_scenario("follow-ups")(
        lambda _: EvalScenario(user=user, workspace=workspace, ui_context=None)
    )
    agent = Agent()

    @agent.tool_plain
    def look_up() -> str:
        return "found"

    seen_by_follow_up = []

    def model_function(messages, info):
        kinds = [part.part_kind for message in messages for part in message.parts]
        if kinds.count("user-prompt") == 2:
            seen_by_follow_up.append(kinds)
            return ModelResponse(parts=[TextPart("Second answer")])
        if "tool-return" in kinds:
            return ModelResponse(parts=[TextPart("First answer")])
        return ModelResponse(parts=[ToolCallPart("look_up", {}, tool_call_id="1")])

    monkeypatch.setattr("baserow_enterprise.assistant.evals.harness.main_agent", agent)
    case = EvalCase(
        id="harness/follow-ups",
        dataset="harness-test",
        prompt="Look it up.",
        follow_ups=("And now?",),
        scenario="follow-ups",
        checks=lambda case, scenario, output: [],
    )
    output, checks = run_case(case, FunctionModel(model_function))

    assert output.answers == ["First answer", "Second answer"]
    assert output.answer == "Second answer"
    assert output.tool_calls == ["look_up"]
    assert output.request_count == 3
    assert seen_by_follow_up == [["user-prompt", "text", "user-prompt"]]
    assert [check.name for check in checks] == ["tool_errors_within_budget"]


@pytest.mark.django_db
def test_tool_fault_replaces_the_chosen_call_and_reports_delivery(
    data_fixture, monkeypatch
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    registry.register_scenario("tool-faults")(
        lambda _: EvalScenario(user=user, workspace=workspace, ui_context=None)
    )
    agent = Agent()
    ran = []

    @agent.tool_plain
    def create_thing(name: str) -> str:
        ran.append(name)
        return "created"

    returns = []

    def model_function(messages, info):
        returns[:] = [
            part.content
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if len(returns) == 2:
            return ModelResponse(parts=[TextPart("The second one failed.")])
        name = f"thing {len(returns) + 1}"
        return ModelResponse(
            parts=[ToolCallPart("create_thing", {"name": name}, tool_call_id=name)]
        )

    monkeypatch.setattr("baserow_enterprise.assistant.evals.harness.main_agent", agent)
    case = EvalCase(
        id="harness/tool-faults",
        dataset="harness-test",
        prompt="Create two things.",
        scenario="tool-faults",
        checks=lambda case, scenario, output: [],
        tool_faults=(
            ToolFault("make_thing|create_*", "The database is read-only.", on_call=2),
            ToolFault("delete_thing", "Never called."),
        ),
    )
    output, checks = run_case(case, FunctionModel(model_function))

    assert ran == ["thing 1"]
    assert returns == ["created", {"error": "The database is read-only."}]
    assert output.tool_calls == ["create_thing", "create_thing"]
    delivered = next(c for c in checks if c.name == "tool_faults_delivered")
    assert not delivered.passed
    assert delivered.hint == "Never failed: delete_thing"


@pytest.mark.django_db
def test_a_rubric_adds_the_judges_verdict_as_a_check(data_fixture, monkeypatch):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    registry.register_scenario("rubric")(
        lambda _: EvalScenario(user=user, workspace=workspace, ui_context=None)
    )
    judged = []

    def judge(messages, rubric):
        judged.append((messages[-1]["content"], rubric))
        return RubricVerdict(passed=False, explanation="Too vague.")

    monkeypatch.setattr(harness, "main_agent", Agent())
    monkeypatch.setattr(harness, "judge_rubric", judge)
    case = EvalCase(
        id="harness/rubric",
        dataset="harness-test",
        prompt="Which table is it?",
        scenario="rubric",
        checks=lambda case, scenario, output: [],
        rubric="Names the table.",
    )
    model = TestModel(call_tools=[], custom_output_text="One of them.")
    _, checks = run_case(case, model)

    assert judged == [("One of them.", "Names the table.")]
    assert (checks[-1].name, checks[-1].passed, checks[-1].hint) == (
        "rubric",
        False,
        "Too vague.",
    )


def test_tool_fault_skips_a_call_the_mode_router_handles():
    faults = harness._ToolFaults((ToolFault("create_tables", "Refused."),))

    async def run_tool(args):
        return "ran"

    result = async_to_sync(faults.execute)(
        None,
        call=SimpleNamespace(tool_name="create_tables"),
        tool_def=SimpleNamespace(metadata={MODE_ROUTER_METADATA_KEY: "database"}),
        args={},
        handler=run_tool,
    )

    assert result == "ran"
    assert not faults.check().passed


def test_mode_redirect_is_not_counted_as_a_failed_tool_call():
    result = SimpleNamespace(
        all_messages=lambda: [
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        outcome="retried",
                        content=mode_redirect_message(
                            "create_workflows", AgentMode.AUTOMATION
                        ),
                        tool_name="create_workflows",
                    ),
                    ToolReturnPart(
                        outcome="retried",
                        content="Missing required workflow name",
                        tool_name="create_workflows",
                    ),
                    RetryFeedbackPart(
                        "An unsupported completion claim",
                        retry=RetryInfo(cause="model_retry"),
                    ),
                ]
            )
        ]
    )

    count, hint = count_tool_errors(result)

    assert count == 2
    assert "Missing required workflow name" in hint
    assert "An unsupported completion claim" in hint
    assert "Switched to" not in hint


def test_refused_call_to_an_unrevealed_tool_is_not_counted_as_a_failed_tool_call():
    deps = SimpleNamespace(mode=AgentMode.DATABASE)

    def create_workflows(name: str):
        return {"created_workflows": [{"id": 1, "name": name}]}

    replies = iter(
        [
            ToolCallPart("create_workflows", {"name": "Orders"}),
            ToolCallPart("search_tools", {"queries": ["create_workflows"]}),
            ToolCallPart("create_workflows", {"name": "Orders"}),
            TextPart("Created Orders."),
        ]
    )
    model = FunctionModel(
        lambda messages, info: ModelResponse(parts=[next(replies)]),
        profile={"supported_native_tools": frozenset()},
    )
    toolset = ModeAwareToolset(FunctionToolset([create_workflows]), deps)
    result = Agent(model=model, toolsets=[toolset], retries=0).run_sync(
        "Create a workflow", deps=deps
    )

    assert any(
        is_retry(part) and part.retry and part.retry.cause == "unavailable_tool"
        for message in result.all_messages()
        for part in message.parts
    )
    assert count_tool_errors(result) == (0, "")
    assert [
        entry["outcome"]
        for entry in harness.format_message_history(result)
        if entry["type"] == "ToolReturnPart"
        and entry["tool_name"] == "create_workflows"
    ] == ["retried", "success"]


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch):
    monkeypatch.setattr(registry, "_cases", {})
    monkeypatch.setattr(registry, "_scenarios", {})


@pytest.fixture(autouse=True)
def _set_test_model(settings):
    settings.BASEROW_ENTERPRISE_ASSISTANT_LLM_MODEL = "groq/test-model"


@pytest.fixture
def configured_workspace(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    provider = AIProviderHandler.create_provider(
        "openai",
        api_key="database-secret",
        workspace=workspace,
        models_data=[
            {
                "model_identifier": "database-model",
                "feature_types": [AI_PROVIDER_FEATURE_KUMA],
            }
        ],
    )
    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        workspace=workspace,
        model=provider.models.get(),
    )
    return user, workspace


def _noop_tool_helpers(workspace) -> ToolHelpers:
    return ToolHelpers(
        lambda x: None,
        lambda x: None,
        model_profile=resolve_assistant_model(
            workspace=workspace, model="groq:test-model"
        ),
    )


@pytest.mark.django_db
class TestBuildAgentRunContext:
    def test_returns_deps_with_tool_catalog_and_toolset(self):
        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)

        ctx = build_agent_run_context(user, workspace, _noop_tool_helpers(workspace))

        assert ctx.deps.tool_catalog
        assert ctx.toolset is not None
        assert ctx.deps.user is user
        assert ctx.deps.workspace is workspace

    def test_passes_concrete_model_and_explicit_profile(self, configured_workspace):
        user, workspace = configured_workspace
        helpers = _noop_tool_helpers(workspace)
        toolset = MagicMock()

        with patch.object(
            assistant_tool_registry,
            "build_toolset",
            return_value=(toolset, "- database: list_tables"),
        ) as build_toolset:
            ctx = build_agent_run_context(user, workspace, helpers)

        assert ctx.toolset is toolset
        assert ctx.deps.tool_helpers.model_profile is helpers.model_profile
        assert (
            resolve_assistant_model(workspace=workspace).model_string
            == "openai:database-model"
        )
        build_toolset.assert_called_once_with(
            user=user,
            workspace=workspace,
            model=ctx.model,
            model_profile=helpers.model_profile,
            deps=ctx.deps,
        )
        assert isinstance(ctx.model, RetryingModel)

    def test_tool_arg_repair_owns_the_concrete_model_lifecycle(self, data_fixture):
        """Preserve the concrete-model regression from the retired eval utilities."""

        class ToolArgs(BaseModel):
            count: int

        user = data_fixture.create_user()
        workspace = data_fixture.create_workspace(user=user)
        model = MagicMock()
        model.__aenter__.return_value = model
        model.__aexit__.return_value = None

        def build_toolset(**kwargs):
            return (
                InlineRefsToolset(
                    MagicMock(),
                    model=kwargs["model"],
                    model_profile=kwargs["model_profile"],
                ),
                "- database: list_tables",
            )

        with (
            patch.object(
                ResolvedAssistantModelProfile, "create_model", return_value=model
            ),
            patch.object(
                assistant_tool_registry, "build_toolset", side_effect=build_toolset
            ),
            patch(
                "pydantic_ai.Agent.run",
                new=AsyncMock(return_value=SimpleNamespace(output='{"count": 2}')),
            ),
        ):
            ctx = build_agent_run_context(
                user, workspace, _noop_tool_helpers(workspace)
            )
            validator = TypeAdapter(ToolArgs)
            ctx.toolset._schemas["example"] = ToolArgs.model_json_schema()
            ctx.toolset._original_validators["example"] = validator
            with pytest.raises(ValidationError) as exc_info:
                validator.validate_python({"total": 2})

            fixed = async_to_sync(ctx.toolset._fix_tool_args)(
                "example", {"total": 2}, exc_info.value
            )

        assert fixed == ToolArgs(count=2)
        model.__aenter__.assert_awaited_once_with()
        model.__aexit__.assert_awaited_once()


class TestAskUserTool:
    def test_records_the_question_and_tells_the_agent_to_stop(self):
        """Asking must be an action the agent can take, not the absence of
        one — otherwise it competes with the prompt's bias toward acting."""

        from baserow_enterprise.assistant.tools.core.tools import ask_user

        deps = SimpleNamespace(pending_question=None)
        result = ask_user(
            SimpleNamespace(deps=deps),
            question="Which table holds your customers?",
            thought="No Customers table found.",
        )

        assert deps.pending_question == "Which table holds your customers?"
        assert "restate this question verbatim" in result

    def test_is_reachable_from_every_mode(self):
        from baserow_enterprise.assistant.deps import AgentMode
        from baserow_enterprise.assistant.tools.routing import is_tool_active

        assert all(is_tool_active("ask_user", mode) for mode in AgentMode)


class TestCountToolErrors:
    def test_empty_response_retry_is_not_a_tool_error(self):
        """pydantic-ai nudges the model after an empty response with a
        no-output retry; it recovers on its own, so it must not
        spend the case's tool-error budget."""

        from baserow_enterprise.assistant.evals.harness import count_tool_errors

        result = SimpleNamespace(
            all_messages=lambda: [
                ModelRequest(
                    parts=[
                        RetryFeedbackPart(
                            "Please return text or call a tool.",
                            retry=RetryInfo(cause="no_output"),
                        )
                    ]
                )
            ]
        )

        assert count_tool_errors(result) == (0, "")

    @pytest.mark.parametrize(
        ("cause", "content", "expected_count"),
        [
            ("unknown_tool", "Choose another tool", 0),
            ("unavailable_tool", "Search before calling this tool", 0),
            ("validation_error", "Invalid field value: Unknown tool name", 1),
        ],
    )
    def test_tool_errors_are_classified_by_retry_cause(
        self, cause, content, expected_count
    ):
        result = SimpleNamespace(
            all_messages=lambda: [
                ModelRequest(
                    parts=[
                        ToolReturnPart(
                            outcome="retried",
                            content=content,
                            tool_name="create_workflows",
                            retry=RetryInfo(cause=cause),
                        )
                    ]
                )
            ]
        )

        count, hint = count_tool_errors(result)
        assert count == expected_count
        assert hint == (f"  - create_workflows: {content}" if expected_count else "")

    def test_router_redirect_is_recognised_from_the_router_itself(self):
        """The harness must not carry its own copy of the redirect wording."""

        from baserow_enterprise.assistant.evals.harness import count_tool_errors
        from baserow_enterprise.assistant.tools.routing import mode_redirect_message

        result = SimpleNamespace(
            all_messages=lambda: [
                ModelRequest(
                    parts=[
                        ToolReturnPart(
                            outcome="retried",
                            content=mode_redirect_message(
                                "create_workflows", AgentMode.AUTOMATION
                            ),
                            tool_name="create_workflows",
                        )
                    ]
                )
            ]
        )

        assert count_tool_errors(result) == (0, "")


class TestExecutedToolCalls:
    """A routed call is rejected and re-issued; only the re-issue ran."""

    def _output(self, messages):
        return EvalRunOutput(
            answer="",
            messages=messages,
            tool_calls=[],
            tool_error_count=0,
            tool_error_hint="",
            sources=[],
            request_count=0,
            duration_s=0.0,
        )

    def test_the_call_the_router_sent_back_is_not_scored(self):
        from baserow_enterprise.assistant.evals.harness import executed_tool_calls
        from baserow_enterprise.assistant.tools.routing import mode_redirect_message

        output = self._output(
            [
                {
                    "role": "assistant",
                    "type": "ToolCallPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "deferred",
                    "args": {"workflows": [{"name": "first guess"}]},
                },
                {
                    "role": "user",
                    "type": "ToolReturnPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "deferred",
                    "content": mode_redirect_message(
                        "create_workflows", AgentMode.AUTOMATION
                    ),
                },
                {
                    "role": "assistant",
                    "type": "ToolCallPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "executed",
                    "args": {"workflows": [{"name": "real request"}]},
                },
            ]
        )

        calls = executed_tool_calls(output, "create_workflows")

        assert [call["tool_call_id"] for call in calls] == ["executed"]

    def test_a_real_validation_retry_leaves_the_call_scored(self):
        from baserow_enterprise.assistant.evals.harness import executed_tool_calls

        output = self._output(
            [
                {
                    "role": "assistant",
                    "type": "ToolCallPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "only",
                    "args": {"workflows": []},
                },
                {
                    "role": "user",
                    "type": "ToolReturnPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "only",
                    "content": "workflows must not be empty",
                },
            ]
        )

        calls = executed_tool_calls(output, "create_workflows")

        assert [call["tool_call_id"] for call in calls] == ["only"]

    def test_a_call_answered_with_a_redirect_result_is_not_scored(self):
        output = self._output(
            [
                {
                    "role": "assistant",
                    "type": "ToolCallPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "deferred",
                    "args": {"workflows": [{"name": "first guess"}]},
                },
                {
                    "role": "user",
                    "type": "ToolReturnPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "deferred",
                    "content": {
                        "changed": False,
                        "mode": AgentMode.AUTOMATION.value,
                        "next_steps": mode_redirect_message(
                            "create_workflows", AgentMode.AUTOMATION
                        ),
                    },
                },
                {
                    "role": "assistant",
                    "type": "ToolCallPart",
                    "tool_name": "create_workflows",
                    "tool_call_id": "executed",
                    "args": {"workflows": [{"name": "real request"}]},
                },
            ]
        )

        calls = executed_tool_calls(output, "create_workflows")

        assert [call["tool_call_id"] for call in calls] == ["executed"]


@pytest.mark.django_db
class TestRunCase:
    def _register_scenario(self, user, workspace):
        @registry.register_scenario("harness-test-scenario")
        def _build(fixtures) -> EvalScenario:
            return EvalScenario(user=user, workspace=workspace, ui_context=None)

    def test_uses_explicit_model_with_production_settings_and_lifecycle(
        self, configured_workspace, settings
    ):
        user, workspace = configured_workspace
        self._register_scenario(user, workspace)
        case = EvalCase(
            id="harness-test/settings",
            dataset="harness-test",
            prompt="say hi",
            scenario="harness-test-scenario",
            checks=lambda case, scenario, output: [],
        )
        model = "groq:openai/gpt-oss-120b"
        test_model = _LifecycleModel(custom_output_text="hello", call_tools=[])
        with (
            patch(
                "baserow_enterprise.assistant.retrying_model._resolve_model",
                return_value=test_model,
            ),
            patch(
                "baserow_enterprise.assistant.evals.harness.main_agent.run",
                wraps=main_agent.run,
            ) as run,
        ):
            output, _ = run_case(case, model)

        assert output.answer == "hello"
        assert isinstance(run.call_args.kwargs["model"], RetryingModel)
        assert run.call_args.kwargs["model_settings"] == get_model_settings(
            model, ORCHESTRATOR
        )
        profile = run.call_args.kwargs["deps"].tool_helpers.model_profile
        assert profile.model_string == model
        assert profile.source == "explicit"
        assert (
            resolve_assistant_model(workspace=workspace).model_string
            == "openai:database-model"
        )
        assert settings.BASEROW_ENTERPRISE_ASSISTANT_LLM_MODEL == "groq/test-model"
        assert test_model.entered
        assert test_model.closed

    def test_ask_user_is_exposed_to_the_agent_and_recorded_as_a_tool_call(self):
        """End-to-end guard for the intent eval checks.

        They assert ``tool_called(output, "ask_user")``, so the tool must be
        reachable through the real toolset AND land in ``output.tool_calls``
        under exactly that name. If either breaks, the ask cases would fail
        forever and the act cases would pass trivially — silently.
        """

        from baserow_enterprise.assistant.evals.harness import tool_called

        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)
        self._register_scenario(user, workspace)

        ctx = build_agent_run_context(user, workspace, _noop_tool_helpers(workspace))
        assert "ask_user" in ctx.deps.tool_catalog

        case = EvalCase(
            id="harness-test/ask-user",
            dataset="harness-test",
            prompt="build me a page for our Customers",
            scenario="harness-test-scenario",
            checks=lambda case, scenario, output: [],
        )

        output, _checks = run_case(case, TestModel(call_tools=["ask_user"]))

        assert "ask_user" in output.tool_calls
        assert tool_called(output, "ask_user") == 1

    def test_returns_output_and_prepends_budget_check(self):
        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)
        self._register_scenario(user, workspace)

        def _checks(case, scenario, output):
            return [
                CheckResult(name="has-no-tool-calls", passed=output.tool_calls == [])
            ]

        case = EvalCase(
            id="harness-test/basic",
            dataset="harness-test",
            prompt="say hi",
            scenario="harness-test-scenario",
            checks=_checks,
        )

        output, results = run_case(
            case,
            TestModel(custom_output_text="hello from test model", call_tools=[]),
        )

        assert output.answer == "hello from test model"
        assert output.tool_calls == []
        assert output.tool_error_count == 0
        assert len(results) == 2
        assert results[0] == CheckResult(
            name="tool_errors_within_budget", passed=True, hint=""
        )
        assert results[1].name == "has-no-tool-calls"
        assert results[1].passed is True

    def test_instance_licence_added_by_a_scenario_ends_with_its_case(self, settings):
        settings.DEBUG = True
        settings.BASEROW_CACHE_TTL_SECONDS = 120
        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)

        def has_rbac() -> bool:
            return LicenseHandler.workspace_has_feature(RBAC, workspace)

        @registry.register_scenario("harness-test-enterprise")
        def _build(fixtures) -> EvalScenario:
            fixtures.enable_enterprise()
            return EvalScenario(user=user, workspace=workspace, ui_context=None)

        during_case = []

        def _checks(case, scenario, output):
            during_case.append(has_rbac())
            return []

        case = EvalCase(
            id="harness-test/enterprise",
            dataset="harness-test",
            prompt="say hi",
            scenario="harness-test-enterprise",
            checks=_checks,
        )
        model = TestModel(custom_output_text="hi", call_tools=[])

        assert not has_rbac()
        run_case(case, model)
        assert during_case == [True]
        assert not has_rbac()

        own_licence = EnterpriseFixtures().enable_enterprise()
        run_case(case, model)
        assert License.objects.get() == own_licence

    def test_scenario_receives_case_mode_and_ui_context(self, monkeypatch):
        """The case's mode and the scenario's ui_context must reach the run's
        deps — otherwise every case silently runs in DATABASE mode with no
        UI context and the whole baseline measures the wrong agent."""

        from baserow_enterprise.assistant.deps import AgentMode

        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)

        @registry.register_scenario("harness-test-scenario-ui")
        def _build(fx) -> EvalScenario:
            return EvalScenario(
                user=user, workspace=workspace, ui_context='{"foo": "bar"}'
            )

        def _checks(case, scenario, output):
            return [CheckResult(name="noop", passed=True)]

        case = EvalCase(
            id="harness-test/ui-context",
            dataset="harness-test",
            prompt="say hi",
            scenario="harness-test-scenario-ui",
            checks=_checks,
            mode=AgentMode.APPLICATION,
        )

        captured = {}
        real_build_context = build_agent_run_context

        def build_context_spy(*args, **kwargs):
            ctx = real_build_context(*args, **kwargs)
            captured["ctx"] = ctx
            return ctx

        monkeypatch.setattr(harness, "build_agent_run_context", build_context_spy)

        output, results = run_case(
            case, TestModel(custom_output_text="hi", call_tools=[])
        )

        assert output.answer == "hi"
        deps = captured["ctx"].deps
        assert deps.mode is AgentMode.APPLICATION
        request_context = deps.tool_helpers.request_context
        assert request_context["ui_context"] == '{"foo": "bar"}'

    def test_runs_the_agent_in_sequential_tool_execution_mode(self, monkeypatch):
        """Production serializes multi-tool-call responses (assistant.py);
        evals must measure the same execution mode, not pydantic-ai's
        parallel default."""

        from pydantic_ai.tool_manager import _parallel_execution_mode_ctx_var

        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)
        self._register_scenario(user, workspace)
        case = EvalCase(
            id="harness-test/sequential-mode",
            dataset="harness-test",
            prompt="say hi",
            scenario="harness-test-scenario",
            checks=lambda case, scenario, output: [],
        )
        seen = {}

        async def run_spy(*args, **kwargs):
            seen["mode"] = _parallel_execution_mode_ctx_var.get()
            return SimpleNamespace(
                output="hello",
                usage=RunUsage(requests=1),
                new_messages=lambda: [],
            )

        monkeypatch.setattr(harness.main_agent, "run", run_spy)

        run_case(case, TestModel(call_tools=[]))

        assert seen["mode"] == "sequential"


class _InstructionSpyModel(TestModel):
    def __init__(self, captured: dict):
        super().__init__()
        self._captured = captured

    async def request(self, messages, model_settings, model_request_parameters):
        self._captured["instructions"] = messages[0].instructions
        return await super().request(messages, model_settings, model_request_parameters)


class TestOverrideAssistantPrompts:
    def test_targets_cover_every_synced_prompt_exactly(self):
        assert set(PROMPT_AGENT_TARGETS) | set(PROMPT_ATTR_TARGETS) == set(
            SYNCED_PROMPTS
        )
        assert not set(PROMPT_AGENT_TARGETS) & set(PROMPT_ATTR_TARGETS)

    def test_agent_target_swaps_static_text_and_keeps_dynamic_instructions(
        self, monkeypatch
    ):
        captured: dict = {}
        agent = Agent(model=_InstructionSpyModel(captured), instructions="STATIC")

        @agent.instructions
        def _dynamic(ctx) -> str:
            return "DYNAMIC"

        monkeypatch.setitem(PROMPT_AGENT_TARGETS, "kuma-system-prompt", agent)

        with override_assistant_prompts({"kuma-system-prompt": "OVERRIDDEN"}):
            asyncio.run(agent.run("hi"))
        assert captured["instructions"] == "OVERRIDDEN\n\nDYNAMIC"

        asyncio.run(agent.run("hi"))
        assert captured["instructions"] == "STATIC\n\nDYNAMIC"

    def test_attr_target_patches_module_constant_and_restores_it(self):
        module, attr = PROMPT_ATTR_TARGETS["kuma-database-sample-rows-agent"]
        original = getattr(module, attr)

        with override_assistant_prompts(
            {"kuma-database-sample-rows-agent": "OVERRIDDEN"}
        ):
            assert getattr(module, attr) == "OVERRIDDEN"

        assert getattr(module, attr) is original

    def test_restores_attr_even_when_body_raises(self):
        module, attr = PROMPT_ATTR_TARGETS["kuma-builder-formula-agent"]
        original = getattr(module, attr)

        with pytest.raises(RuntimeError):
            with override_assistant_prompts(
                {"kuma-builder-formula-agent": "OVERRIDDEN"}
            ):
                raise RuntimeError("boom")

        assert getattr(module, attr) is original

    def test_unknown_prompt_name_raises(self):
        with pytest.raises(ValueError, match="Unknown assistant prompt"):
            with override_assistant_prompts({"nope": "text"}):
                pass

    def test_empty_overrides_is_a_noop(self):
        with override_assistant_prompts({}):
            pass


class _LifecycleModel(TestModel):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.entered = False
        self.closed = False

    async def __aenter__(self):
        self.entered = True
        return await super().__aenter__()

    async def __aexit__(self, *args):
        self.closed = True
        return await super().__aexit__(*args)


class _HangingModel(_LifecycleModel):
    """Never answers, and records whether its request was actually cancelled."""

    def __init__(self, cancelled: threading.Event):
        super().__init__()
        self._cancelled = cancelled

    async def request(self, *args, **kwargs):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self._cancelled.set()
            raise
        return await super().request(*args, **kwargs)


@pytest.mark.django_db
class TestCaseTimeout:
    def _register_scenario(self):
        fixtures = make_fixtures()
        user = fixtures.create_user()
        workspace = fixtures.create_workspace(user=user)

        @registry.register_scenario("timeout-test-scenario")
        def _build(_fixtures) -> EvalScenario:
            return EvalScenario(user=user, workspace=workspace, ui_context=None)

    def _case(self, case_id: str) -> EvalCase:
        return EvalCase(
            id=case_id,
            dataset="harness-test",
            prompt="say hi",
            scenario="timeout-test-scenario",
            checks=lambda case, scenario, output: [],
        )

    def test_default_budget_is_two_minutes(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_CASE_TIMEOUT", raising=False)

        assert get_case_timeout_s() == 120

    def test_budget_is_overridable_by_env(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", "0.25")

        assert get_case_timeout_s() == 0.25

    def test_a_hung_case_is_cancelled_not_abandoned(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", "0.3")
        self._register_scenario()
        cancelled = threading.Event()
        model = _HangingModel(cancelled)

        began = time.monotonic()
        with pytest.raises(EvalCaseTimeout, match="db/hangs exceeded 0.3s"):
            run_case(self._case("db/hangs"), model)
        elapsed = time.monotonic() - began

        # The reason for wait_for over a worker thread: the provider call
        # really stops, instead of running on and burning quota.
        assert cancelled.is_set(), "the model request was abandoned, not cancelled"
        assert model.entered
        assert model.closed
        assert elapsed < 5, f"took {elapsed:.1f}s — it waited for the model"

    def test_a_timed_out_case_tells_its_tools_to_stop(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", "0.3")
        self._register_scenario()
        created: list[ToolHelpers] = []

        def _recording_tool_helpers(*args, **kwargs) -> ToolHelpers:
            created.append(ToolHelpers(*args, **kwargs))
            return created[-1]

        monkeypatch.setattr(
            "baserow_enterprise.assistant.evals.harness.ToolHelpers",
            _recording_tool_helpers,
        )

        with pytest.raises(EvalCaseTimeout):
            run_case(self._case("db/hangs"), _HangingModel(threading.Event()))

        assert created[0].is_cancelled

    def test_a_normal_case_is_untouched_by_the_budget(self):
        self._register_scenario()

        output, checks = run_case(
            self._case("db/fast"),
            TestModel(custom_output_text="hello", call_tools=[]),
        )

        assert output.answer == "hello"
        assert [c.name for c in checks] == ["tool_errors_within_budget"]

    def test_the_loop_still_works_after_a_timeout(self, monkeypatch):
        """A cancelled run must not poison the shared event loop for the
        cases that follow it — the worker runs every case on the same loop."""

        self._register_scenario()
        monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", "0.3")
        with pytest.raises(EvalCaseTimeout):
            run_case(self._case("db/hangs"), _HangingModel(threading.Event()))

        monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", "30")
        output, _checks = run_case(
            self._case("db/after"),
            TestModel(custom_output_text="still working", call_tools=[]),
        )

        assert output.answer == "still working"


class TestCaseToolCleanup:
    @pytest.fixture
    def isolated_case(self, monkeypatch):
        """Use a real agent/tool executor without creating a database scenario."""

        monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", "0.1")
        monkeypatch.setattr(harness, "_cleanup_error", None)
        monkeypatch.setattr(harness, "load_all", lambda: None)
        monkeypatch.setattr(harness, "make_fixtures", MagicMock())
        scenario = SimpleNamespace(user=None, workspace=None, ui_context=None)
        monkeypatch.setattr(harness, "get_scenario", lambda _: lambda _: scenario)
        profile = SimpleNamespace(get_settings=lambda _: {})
        monkeypatch.setattr(harness, "resolve_assistant_model", lambda **_: profile)
        monkeypatch.setattr(harness, "main_agent", Agent())

        def configure(tool):
            def build_context(user, workspace, helpers, *, model):
                return SimpleNamespace(
                    deps=AssistantDeps(
                        user=user, workspace=workspace, tool_helpers=helpers
                    ),
                    model=model,
                    toolset=FunctionToolset([tool]),
                )

            monkeypatch.setattr(harness, "build_agent_run_context", build_context)
            return EvalCase(
                id="db/sync-tool",
                dataset="harness-test",
                prompt="run the tool",
                scenario="test",
                checks=lambda *args: [],
            )

        return configure

    @pytest.mark.parametrize("async_wrapper", [False, True])
    def test_waits_for_running_tool_before_restoring_prompts_or_next_case(
        self, isolated_case, async_wrapper
    ):
        started, release, finished = (threading.Event() for _ in range(3))
        effects = []
        module, attr = PROMPT_ATTR_TARGETS["kuma-builder-formula-agent"]
        original = getattr(module, attr)

        def blocked_tool(ctx: RunContext[AssistantDeps]) -> str:
            started.set()
            # Timing from here keeps a slow case setup from releasing the tool early.
            timer.start()
            try:
                # Model an operation already in progress between checkpoints.
                release.wait(3)
                effects.append(getattr(module, attr))
                ctx.deps.tool_helpers.raise_if_cancelled()
                effects.append("next operation")
                return "done"
            finally:
                finished.set()

        async def async_tool(ctx: RunContext[AssistantDeps]) -> str:
            # search_user_docs uses this path rather than Pydantic's executor.
            return await sync_to_async(blocked_tool)(ctx)

        case = isolated_case(async_tool if async_wrapper else blocked_tool)
        timer = threading.Timer(0.4, release.set)
        try:
            with pytest.raises(EvalCaseTimeout):
                with override_assistant_prompts(
                    {"kuma-builder-formula-agent": "CASE PROMPT"}
                ):
                    run_case(case, TestModel())

            assert started.is_set()
            assert finished.is_set(), "the timed-out tool outlived its case"
            assert effects == ["CASE PROMPT"]
            assert getattr(module, attr) is original
            output, _ = run_case(
                case, TestModel(custom_output_text="next case", call_tools=[])
            )
            assert output.answer == "next case"
            assert effects == ["CASE PROMPT"]
        finally:
            release.set()
            timer.cancel()
            finished.wait(3)

    def test_a_stuck_tool_blocks_later_cases_and_prompt_overrides(
        self, isolated_case, monkeypatch
    ):
        monkeypatch.setattr(harness, "TOOL_CLEANUP_TIMEOUT_S", 0.1)
        release, finished = threading.Event(), threading.Event()
        module, attr = PROMPT_ATTR_TARGETS["kuma-builder-formula-agent"]
        # The restart-only path intentionally retains this value. Restore it
        # after the test's controlled tool has exited.
        monkeypatch.setattr(module, attr, getattr(module, attr))

        def stuck_tool() -> str:
            try:
                release.wait(3)
                return "done"
            finally:
                finished.set()

        case = isolated_case(stuck_tool)
        began = time.monotonic()
        try:
            with pytest.raises(EvalCaseCleanupError, match="Restart the eval runner"):
                with override_assistant_prompts(
                    {"kuma-builder-formula-agent": "STUCK CASE"}
                ):
                    run_case(case, TestModel())

            assert time.monotonic() - began < 2
            assert not finished.is_set()
            assert getattr(module, attr) == "STUCK CASE"
            with pytest.raises(EvalCaseCleanupError):
                with override_assistant_prompts(
                    {"kuma-builder-formula-agent": "NEXT CASE"}
                ):
                    pytest.fail("a second case was allowed to replace prompts")
            assert getattr(module, attr) == "STUCK CASE"
            with patch.object(harness, "make_fixtures") as make:
                with pytest.raises(EvalCaseCleanupError):
                    run_case(case, TestModel(call_tools=[]))
                make.assert_not_called()
        finally:
            release.set()
            assert finished.wait(3)

    def test_async_client_cleanup_also_has_a_bounded_budget(
        self, isolated_case, monkeypatch
    ):
        monkeypatch.setattr(harness, "TOOL_CLEANUP_TIMEOUT_S", 0.1)
        release = asyncio.Event()
        cleanup_tasks = []

        class StuckClosingModel(_HangingModel):
            async def __aexit__(self, *args):
                cleanup_tasks.append(asyncio.current_task())
                await release.wait()
                return await super().__aexit__(*args)

        def unused_tool() -> str:
            return "done"

        case = isolated_case(unused_tool)
        model = StuckClosingModel(threading.Event())
        began = time.monotonic()
        try:
            with pytest.raises(EvalCaseCleanupError, match="Restart the eval runner"):
                run_case(case, model)

            assert time.monotonic() - began < 2
            assert cleanup_tasks
            assert not model.closed
            with pytest.raises(EvalCaseCleanupError):
                run_case(case, TestModel(call_tools=[]))
        finally:
            release.set()
            harness.run_until_complete(
                asyncio.gather(*cleanup_tasks, return_exceptions=True)
            )
        assert model.closed

    def test_a_timed_out_case_starts_no_new_model_call(self, isolated_case):
        requests: list[list] = []

        # Async on purpose: a sync one would be refused by the draining executor.
        async def respond(messages, info) -> ModelResponse:
            requests.append(messages)
            return ModelResponse(parts=[TextPart(content="Done")])

        def tool_with_a_sub_agent(ctx: RunContext[AssistantDeps]) -> str:
            helpers = ctx.deps.tool_helpers
            deadline = time.monotonic() + 3
            while not helpers.is_cancelled and time.monotonic() < deadline:
                time.sleep(0.01)
            sub_agent_run = run_agent_sync_with_model(
                Agent(output_type=str),
                "Help the tool",
                model=RetryingModel(FunctionModel(respond)),
            )
            return sub_agent_run.output

        case = isolated_case(tool_with_a_sub_agent)
        with pytest.raises(EvalCaseTimeout):
            run_case(case, TestModel())

        assert requests == []


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_timeout_env_var_falls_back_to_the_default(monkeypatch, value):
    """docker-compose writes ${VAR:-} as an empty string, not an absent key,
    so float("") would crash the runner at startup."""

    monkeypatch.setenv("BASEROW_EVAL_CASE_TIMEOUT", value)

    assert get_case_timeout_s() == 120


@pytest.mark.django_db
class TestModelFailureBoundary:
    @pytest.fixture
    def case(self, data_fixture, monkeypatch):
        user = data_fixture.create_user()
        workspace = data_fixture.create_workspace(user=user)
        registry.register_scenario("error-boundary")(
            lambda _: EvalScenario(user=user, workspace=workspace, ui_context=None)
        )
        monkeypatch.setattr(harness, "main_agent", Agent())
        return EvalCase(
            id="harness/error-boundary",
            dataset="harness-test",
            prompt="Say hello",
            scenario="error-boundary",
            checks=MagicMock(return_value=[]),
        )

    @pytest.mark.parametrize(
        "error_type", [UsageLimitExceeded, UnexpectedModelBehavior]
    )
    def test_only_known_agent_failures_are_classified(
        self, case, monkeypatch, error_type
    ):
        error = error_type("The model exhausted its budget")
        monkeypatch.setattr(
            harness, "run_agent_with_model", AsyncMock(side_effect=error)
        )

        with pytest.raises(EvalCaseModelError) as raised:
            run_case(case, TestModel(call_tools=[]))

        assert raised.value.error is error
        assert raised.value.__cause__ is error
        case.checks.assert_not_called()

    @pytest.mark.parametrize(
        "phase, error",
        [
            ("setup", UsageLimitExceeded("Setup failed")),
            ("setup", UnexpectedModelBehavior("Setup failed")),
            ("setup", UserError("Missing API key")),
            ("agent", UserError("Invalid model configuration")),
            ("agent", ModelHTTPError(401, "test-model")),
            ("agent", ModelHTTPError(404, "unknown-model")),
            ("agent", OperationalError("Database connection lost")),
            ("agent", RuntimeError("Unexpected tool failure")),
            ("checks", UsageLimitExceeded("A check failed")),
            ("checks", UnexpectedModelBehavior("A check failed")),
            ("checks", TimeoutError("A check timed out")),
            ("checks", AttributeError("A check failed")),
            ("output", AttributeError("Output formatting failed")),
        ],
    )
    def test_other_failures_escape_without_becoming_model_scores(
        self, case, monkeypatch, phase, error
    ):
        if phase == "setup":
            monkeypatch.setattr(
                harness, "build_agent_run_context", MagicMock(side_effect=error)
            )
        elif phase == "agent":
            monkeypatch.setattr(
                harness, "run_agent_with_model", AsyncMock(side_effect=error)
            )
        elif phase == "checks":
            case.checks.side_effect = error
        else:
            monkeypatch.setattr(
                harness, "format_message_history", MagicMock(side_effect=error)
            )

        with pytest.raises(type(error)) as raised:
            run_case(case, TestModel(custom_output_text="Hello", call_tools=[]))

        assert raised.value is error


# The tools run on the executor's thread, which only sees committed data.
@pytest.mark.django_db(transaction=True)
def test_a_case_runs_with_its_feature_flags_turned_on(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    registry.register_scenario("builds-agent")(
        lambda _: EvalScenario(user=user, workspace=workspace, ui_context=None)
    )

    def model_function(messages, info):
        if len(messages) == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "apply_agent_setup",
                        {"setup": {"name": "Triage"}, "thought": "t"},
                        tool_call_id="apply",
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("Created Triage.")])

    case = EvalCase(
        id="harness/builds-agent",
        dataset="harness-test",
        prompt="Build Triage.",
        scenario="builds-agent",
        checks=lambda case, scenario, output: [],
        mode=AgentMode.AGENT,
    )
    output, _ = run_case(case, FunctionModel(model_function))

    assert output.answer == "Created Triage."
    assert AgentApplication.objects.get(workspace=workspace).name == "Triage"
