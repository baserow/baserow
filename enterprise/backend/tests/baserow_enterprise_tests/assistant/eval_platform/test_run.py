import json
import subprocess
from contextlib import ExitStack, contextmanager
from unittest.mock import ANY, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError

import httpx
import pytest
from loguru import logger
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode
from phoenix.client.resources.datasets import Dataset
from phoenix.client.resources.experiments import Experiments
from pydantic_ai.exceptions import (
    ModelHTTPError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
    UserError,
)

from baserow_enterprise.assistant.deps import AgentMode
from baserow_enterprise.assistant.evals import gitinfo, registry
from baserow_enterprise.assistant.evals.control import RunControl
from baserow_enterprise.assistant.evals.harness import (
    EvalCaseCleanupError,
    EvalCaseModelError,
    EvalCaseTimeout,
)
from baserow_enterprise.assistant.evals.judge import JudgeVerdict
from baserow_enterprise.assistant.evals.models import DEFAULT_EVAL_MODEL
from baserow_enterprise.assistant.evals.run import (
    _adhoc_checks,
    _experiment_metadata,
    _fetch_prompt_overrides,
    answer_quality,
    case_for_example,
    checklist,
    passed,
    prompt_from_example_input,
    run_case_for_experiment,
    run_experiment_for,
)
from baserow_enterprise.assistant.evals.types import (
    CheckResult,
    EvalCase,
    EvalRunOutput,
    EvalUsage,
)


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch):
    monkeypatch.setattr(registry, "_cases", {})
    monkeypatch.setattr(registry, "_scenarios", {})


def _noop_checks(case, scenario, output):
    return []


def _expected_model_settings(model: str) -> dict:
    """Resolved from the profile, so a profile change updates the expectation."""

    from baserow_enterprise.assistant.model_profiles import (
        ORCHESTRATOR,
        get_model_settings,
    )

    return dict(get_model_settings(model, ORCHESTRATOR))


def _make_case(case_id: str, **overrides) -> EvalCase:
    defaults = dict(
        dataset="kuma-database",
        prompt="do the thing",
        scenario="empty-workspace",
        checks=_noop_checks,
        mode=AgentMode.DATABASE,
        max_iters=15,
        max_tool_errors=0,
        requires_knowledge_base=False,
        metadata={},
    )
    defaults.update(overrides)
    return EvalCase(id=case_id, **defaults)


def _make_output(**overrides) -> EvalRunOutput:
    defaults = dict(
        answer="the answer",
        messages=[],
        tool_calls=["list_tables"],
        tool_error_count=0,
        tool_error_hint="",
        sources=[],
        request_count=2,
        duration_s=1.5,
    )
    defaults.update(overrides)
    return EvalRunOutput(**defaults)


class TestGetGitInfo:
    def test_evaluator_fingerprint_tracks_nested_check_source_not_snapshot(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(gitinfo, "__file__", str(tmp_path / "gitinfo.py"))
        checks = tmp_path / "datasets"
        checks.mkdir()
        source = checks / "builder.py"
        source.write_text("return old_checks\n")
        original = gitinfo.get_evaluator_source_hash()
        (tmp_path / "baseline.json").write_text('{"old_results": true}')
        assert gitinfo.get_evaluator_source_hash() == original
        source.write_text("return stronger_checks\n")
        assert gitinfo.get_evaluator_source_hash() != original

    def test_uses_git_subprocess_when_available(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_GIT_BRANCH", raising=False)
        monkeypatch.delenv("BASEROW_EVAL_GIT_COMMIT", raising=False)

        def fake_run(args, **kwargs):
            if args[-2:] == ["--abbrev-ref", "HEAD"]:
                return subprocess.CompletedProcess(args, 0, stdout="feature/x\n")
            return subprocess.CompletedProcess(args, 0, stdout="a1b2c3d\n")

        with patch(
            "baserow_enterprise.assistant.evals.gitinfo.subprocess.run",
            side_effect=fake_run,
        ):
            info = gitinfo.get_git_info()

        assert info == {"git_branch": "feature/x", "git_commit": "a1b2c3d"}

    def test_subprocess_takes_precedence_over_env_vars(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_GIT_BRANCH", "env-branch-should-not-be-used")

        with patch(
            "baserow_enterprise.assistant.evals.gitinfo.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="real-branch\n"),
        ):
            info = gitinfo.get_git_info()

        assert info["git_branch"] == "real-branch"

    def test_falls_back_to_env_vars_when_subprocess_raises(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_GIT_BRANCH", "env-branch")
        monkeypatch.setenv("BASEROW_EVAL_GIT_COMMIT", "env-commit")

        with patch(
            "baserow_enterprise.assistant.evals.gitinfo.subprocess.run",
            side_effect=FileNotFoundError,
        ):
            info = gitinfo.get_git_info()

        assert info == {"git_branch": "env-branch", "git_commit": "env-commit"}

    def test_falls_back_to_env_vars_on_nonzero_exit(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_GIT_BRANCH", "env-branch")
        monkeypatch.delenv("BASEROW_EVAL_GIT_COMMIT", raising=False)

        with patch(
            "baserow_enterprise.assistant.evals.gitinfo.subprocess.run",
            return_value=subprocess.CompletedProcess([], 128, stdout=""),
        ):
            info = gitinfo.get_git_info()

        assert info == {"git_branch": "env-branch"}

    def test_falls_back_to_env_vars_on_timeout(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_GIT_BRANCH", "env-branch")
        monkeypatch.setenv("BASEROW_EVAL_GIT_COMMIT", "env-commit")

        with patch(
            "baserow_enterprise.assistant.evals.gitinfo.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="git", timeout=2),
        ):
            info = gitinfo.get_git_info()

        assert info == {"git_branch": "env-branch", "git_commit": "env-commit"}

    def test_returns_empty_dict_when_nothing_resolves(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_GIT_BRANCH", raising=False)
        monkeypatch.delenv("BASEROW_EVAL_GIT_COMMIT", raising=False)

        with patch(
            "baserow_enterprise.assistant.evals.gitinfo.subprocess.run",
            side_effect=FileNotFoundError,
        ):
            info = gitinfo.get_git_info()

        assert info == {}


class TestChecklistEvaluator:
    def test_score_is_passed_over_total(self):
        checks = [
            {"name": "a", "passed": True, "hint": ""},
            {"name": "b", "passed": False, "hint": "missing X"},
        ]

        result = checklist({"checks": checks})

        assert result == {"score": 0.5, "explanation": "✗ b — missing X"}

    def test_all_passed_has_no_explanation(self):
        checks = [{"name": "a", "passed": True, "hint": ""}]

        result = checklist({"checks": checks})

        assert result == {"score": 1.0, "explanation": None}

    def test_zero_checks_scores_zero(self):
        result = checklist({"checks": []})

        assert result == {"score": 0.0, "explanation": None}

    def test_skipped_output_scores_empty_result(self):
        """Skipped cases must stay out of aggregates, not score 0.0."""

        result = checklist({"skipped": "knowledge base unavailable"})

        assert result == {}

    def test_multiple_failures_joined_by_newline(self):
        checks = [
            {"name": "a", "passed": False, "hint": "first"},
            {"name": "b", "passed": False, "hint": "second"},
        ]

        result = checklist({"checks": checks})

        assert result["explanation"] == "✗ a — first\n✗ b — second"


class TestPassedEvaluator:
    def test_true_when_all_checks_passed(self):
        checks = [
            {"name": "tool_errors_within_budget", "passed": True, "hint": ""},
            {"name": "a", "passed": True, "hint": ""},
        ]

        assert passed({"checks": checks}) is True

    def test_false_when_any_check_failed(self):
        checks = [
            {"name": "tool_errors_within_budget", "passed": True, "hint": ""},
            {"name": "b", "passed": False, "hint": "bad"},
        ]

        assert passed({"checks": checks}) is False

    def test_true_when_no_checks(self):
        assert passed({"checks": []}) is True

    def test_skipped_output_scores_empty_result(self):
        """Skipped cases must stay out of aggregates, not count as passing."""

        result = passed({"skipped": "knowledge base unavailable"})

        assert result == {}


class TestRunCaseForExperiment:
    def test_skips_kb_gated_case_when_kb_unavailable(self):
        case = _make_case("kb/case-1", requires_knowledge_base=True)

        with patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case:
            result = run_case_for_experiment(
                case, "groq:test-model", kb_available=False
            )

        mock_run_case.assert_not_called()
        assert result == {"skipped": "knowledge base unavailable"}

    def test_runs_kb_gated_case_when_kb_available(self):
        case = _make_case("kb/case-1", requires_knowledge_base=True)
        output = _make_output()
        checks = [CheckResult(name="tool_errors_within_budget", passed=True)]

        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            return_value=(output, checks),
        ) as mock_run_case:
            result = run_case_for_experiment(case, "groq:test-model", kb_available=True)

        mock_run_case.assert_called_once_with(case, "groq:test-model")
        assert result["answer"] == "the answer"

    def test_non_kb_case_runs_regardless_of_kb_availability(self):
        case = _make_case("db/case-1", requires_knowledge_base=False)
        output = _make_output()

        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            return_value=(output, []),
        ) as mock_run_case:
            run_case_for_experiment(case, "groq:test-model", kb_available=False)

        mock_run_case.assert_called_once()

    def test_output_dict_shape(self):
        case = _make_case("db/case-1")
        usage = EvalUsage(input_tokens=1200, output_tokens=40, cache_read_tokens=900)
        output = _make_output(sources=["a", "b"], usage=usage)
        checks = [
            CheckResult(name="tool_errors_within_budget", passed=True),
            CheckResult(name="answer_mentions_table", passed=False, hint="no mention"),
        ]

        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            return_value=(output, checks),
        ):
            result = run_case_for_experiment(case, "groq:test-model", kb_available=True)

        assert result == {
            "question": "do the thing",
            "judge_docs": False,
            "answer": "the answer",
            "tool_calls": ["list_tables"],
            "tool_error_count": 0,
            "checks": [
                {"name": "tool_errors_within_budget", "passed": True, "hint": ""},
                {
                    "name": "answer_mentions_table",
                    "passed": False,
                    "hint": "no mention",
                },
            ],
            "score": 0.5,
            "passed": False,
            "sources": ["a", "b"],
            "sources_count": 2,
            "request_count": 2,
            "duration_s": 1.5,
            "usage": {
                "input_tokens": 1200,
                "output_tokens": 40,
                "cache_read_tokens": 900,
                "cache_write_tokens": 0,
                "largest_request_tokens": 0,
            },
        }

    def test_sources_are_serialized_to_plain_strings(self):
        case = _make_case("db/case-1")
        output = _make_output(sources=[{"url": "https://x"}, "https://y"])

        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            return_value=(output, []),
        ):
            result = run_case_for_experiment(case, "groq:test-model", kb_available=True)

        assert result["sources"] == ["{'url': 'https://x'}", "https://y"]


def _docs_output(**overrides):
    output = {
        "question": "How do I share a view?",
        "judge_docs": True,
        "answer": "the answer",
        "sources": ["https://x"],
    }
    output.update(overrides)
    return output


class TestAnswerQualityEvaluator:
    def test_non_docs_output_scores_empty(self):
        result = answer_quality(_docs_output(judge_docs=False), {})

        assert result == {}

    def test_output_without_judge_docs_flag_scores_empty(self):
        result = answer_quality(
            {"answer": "a", "sources": []}, {"expected_keywords": ["x"]}
        )

        assert result == {}

    def test_skipped_output_scores_empty(self):
        result = answer_quality(
            {"skipped": "knowledge base unavailable"},
            {"expected_keywords": ["x"]},
        )

        assert result == {}

    def test_judge_exception_scores_empty_and_warns(self):
        with (
            patch(
                "baserow_enterprise.assistant.evals.run.judge_docs_answer",
                side_effect=RuntimeError("judge is down"),
            ),
            patch("baserow_enterprise.assistant.evals.run.logger") as mock_logger,
        ):
            result = answer_quality(_docs_output(), {"expected_keywords": ["x"]})

        assert result == {}
        mock_logger.warning.assert_called_once()

    def test_success_returns_score_and_explanation(self):
        verdict = JudgeVerdict(score=0.75, explanation="Mostly right.")

        with patch(
            "baserow_enterprise.assistant.evals.run.judge_docs_answer",
            return_value=verdict,
        ) as mock_judge:
            result = answer_quality(_docs_output(), {"expected_keywords": ["share"]})

        mock_judge.assert_called_once_with(
            question="How do I share a view?",
            answer="the answer",
            sources=["https://x"],
            keywords=["share"],
            reference_answer=None,
        )
        assert result == {"score": 0.75, "explanation": "Mostly right."}

    def test_accepts_expected_param_for_phoenix_binding(self):
        """Phoenix's evaluator binder passes the example's output as `expected`."""

        import inspect

        assert "expected" in inspect.signature(answer_quality).parameters

    def test_passes_reference_answer_from_expected_output(self):
        verdict = JudgeVerdict(score=0.9, explanation="Matches the reference.")

        with patch(
            "baserow_enterprise.assistant.evals.run.judge_docs_answer",
            return_value=verdict,
        ) as mock_judge:
            result = answer_quality(
                _docs_output(),
                {"expected_keywords": ["share"]},
                {"reference_answer": "Use the share button."},
            )

        mock_judge.assert_called_once_with(
            question="How do I share a view?",
            answer="the answer",
            sources=["https://x"],
            keywords=["share"],
            reference_answer="Use the share button.",
        )
        assert result == {"score": 0.9, "explanation": "Matches the reference."}

    def test_missing_reference_answer_in_expected_passes_none(self):
        verdict = JudgeVerdict(score=0.5, explanation="ok")

        with patch(
            "baserow_enterprise.assistant.evals.run.judge_docs_answer",
            return_value=verdict,
        ) as mock_judge:
            answer_quality(_docs_output(question="q", answer="a", sources=[]), {}, {})

        mock_judge.assert_called_once_with(
            question="q", answer="a", sources=[], keywords=[], reference_answer=None
        )

    def test_empty_reference_answer_string_passes_none(self):
        verdict = JudgeVerdict(score=0.5, explanation="ok")

        with patch(
            "baserow_enterprise.assistant.evals.run.judge_docs_answer",
            return_value=verdict,
        ) as mock_judge:
            answer_quality(
                _docs_output(question="q", answer="a", sources=[]),
                {},
                {"reference_answer": ""},
            )

        mock_judge.assert_called_once_with(
            question="q", answer="a", sources=[], keywords=[], reference_answer=None
        )

    def test_no_expected_arg_defaults_to_none_reference(self):
        """`expected` is absent when called outside Phoenix's evaluator binding."""

        verdict = JudgeVerdict(score=0.5, explanation="ok")

        with patch(
            "baserow_enterprise.assistant.evals.run.judge_docs_answer",
            return_value=verdict,
        ) as mock_judge:
            answer_quality(_docs_output(question="q", answer="a", sources=[]), {})

        mock_judge.assert_called_once_with(
            question="q", answer="a", sources=[], keywords=[], reference_answer=None
        )


class _FakeExperimentsAPI:
    def __init__(self):
        self.run_experiment_calls: list[dict] = []
        self.create_calls: list[dict] = []
        self.log_run_calls: list[dict] = []
        self.log_evaluation_calls: list[dict] = []
        self.get_experiment_calls: list[dict] = []
        self._run_id_counter = 0

    def run_experiment(self, **kwargs):
        self.run_experiment_calls.append(kwargs)
        return {"experiment_id": "exp-1", "dataset_id": "ds-1"}

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        return {"id": "exp-2", "dataset_id": kwargs["dataset_id"]}

    def log_run(self, **kwargs):
        self.log_run_calls.append(kwargs)
        self._run_id_counter += 1
        return {"id": f"run-{self._run_id_counter}"}

    def log_evaluation(self, **kwargs):
        self.log_evaluation_calls.append(kwargs)

    def get_experiment(self, **kwargs):
        self.get_experiment_calls.append(kwargs)
        return {"experiment_id": kwargs["experiment_id"], "dataset_id": "ds-1"}

    def get_experiment_url(self, **kwargs):
        return f"http://phoenix/datasets/{kwargs['dataset_id']}/experiments/{kwargs['experiment_id']}"


class _FakeDataset:
    def __init__(self, examples):
        self.id = "ds-1"
        self.version_id = "v1"
        self.examples = examples


class _FakeDatasetsAPI:
    def __init__(self, dataset):
        self._dataset = dataset
        self.get_dataset_calls: list[dict] = []

    def get_dataset(self, **kwargs):
        self.get_dataset_calls.append(kwargs)
        return self._dataset


class _FakeClient:
    def __init__(self, dataset):
        self.experiments = _FakeExperimentsAPI()
        self.datasets = _FakeDatasetsAPI(dataset)


class _ExampleStub:
    def __init__(self, case_id, input=None, example_id="ex-1"):
        self.metadata = {"case_id": case_id} if case_id else {}
        self.input = input if input is not None else {"prompt": "do the thing"}
        self.id = example_id


class TestRunExperimentForFullDataset:
    @pytest.mark.parametrize("case_ids", [None, ["docs/example"]])
    def test_docs_without_knowledge_base_fails_before_creating_experiment(
        self, case_ids
    ):
        client = _FakeClient(_FakeDataset([]))
        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
        ):
            mock_kb_cls.return_value.can_search.return_value = False
            with pytest.raises(ValueError, match="sync_knowledge_base"):
                run_experiment_for("kuma-docs", "groq:test-model", case_ids=case_ids)

        assert not client.experiments.run_experiment_calls
        assert not client.experiments.create_calls

    def test_calls_run_experiment_with_dataset_and_evaluators(self):
        registry.register_case(_make_case("db/case-1"))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.prompt_hashes",
                return_value={"kuma-system-prompt": "abc123"},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_git_info",
                return_value={"git_branch": "my-branch", "git_commit": "deadbee"},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_judge_model",
                return_value="groq:openai/gpt-oss-120b",
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                runs=2,
                experiment_name="exp-name",
                runner_run_id="local-run",
            )

        assert len(client.experiments.run_experiment_calls) == 1
        call_kwargs = client.experiments.run_experiment_calls[0]
        assert call_kwargs["dataset"] is dataset
        assert call_kwargs["evaluators"] == [checklist, passed, answer_quality]
        assert call_kwargs["experiment_name"] == "exp-name"
        assert call_kwargs["experiment_metadata"] == {
            "model": "groq:test-model",
            "harness_version": 7,
            "evaluator_source_hash": gitinfo.get_evaluator_source_hash(),
            "runner_run_id": "local-run",
            "model_settings": _expected_model_settings("groq:test-model"),
            "judge_model": "groq:openai/gpt-oss-120b",
            "prompts": {"kuma-system-prompt": "abc123"},
            "git_branch": "my-branch",
            "git_commit": "deadbee",
        }
        assert call_kwargs["repetitions"] == 2

    def test_experiment_metadata_omits_git_info_when_unresolved(self):
        registry.register_case(_make_case("db/case-1"))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.prompt_hashes",
                return_value={},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_git_info",
                return_value={},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_judge_model",
                return_value="groq:openai/gpt-oss-120b",
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "groq:test-model")

        call_kwargs = client.experiments.run_experiment_calls[0]
        assert call_kwargs["experiment_metadata"] == {
            "model": "groq:test-model",
            "harness_version": 7,
            "evaluator_source_hash": gitinfo.get_evaluator_source_hash(),
            "runner_run_id": None,
            "model_settings": _expected_model_settings("groq:test-model"),
            "judge_model": "groq:openai/gpt-oss-120b",
            "prompts": {},
        }

    def test_task_closure_resolves_case_by_metadata_and_runs_it(self):
        registry.register_case(_make_case("db/case-1"))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)
        output = _make_output()

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(output, []),
            ) as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "groq:test-model")
            task = client.experiments.run_experiment_calls[0]["task"]
            result = task(_ExampleStub("db/case-1"))

        mock_run_case.assert_called_once()
        assert result["answer"] == "the answer"

    def test_kb_gated_case_skipped_via_task_closure(self):
        registry.register_case(_make_case("kb/case-1", requires_knowledge_base=True))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = False

            run_experiment_for("kuma-knowledge-base", "groq:test-model")
            task = client.experiments.run_experiment_calls[0]["task"]
            result = task(_ExampleStub("kb/case-1"))

        mock_run_case.assert_not_called()
        assert result == {"skipped": "knowledge base unavailable"}

    def test_kb_availability_checked_once_per_experiment(self):
        registry.register_case(_make_case("db/case-1"))
        registry.register_case(_make_case("kb/case-2", requires_knowledge_base=True))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "groq:test-model")
            task = client.experiments.run_experiment_calls[0]["task"]
            task(_ExampleStub("db/case-1"))
            task(_ExampleStub("kb/case-2"))

        mock_kb_cls.return_value.can_search.assert_called_once()

    def test_foreign_example_without_case_id_runs_as_adhoc_case(self):
        """A UI-added example runs against the default scenario, not skipped."""

        registry.register_case(_make_case("db/case-1"))
        registry.register_scenario("empty-workspace")(lambda fx: None)
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ) as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "groq:test-model")
            task = client.experiments.run_experiment_calls[0]["task"]
            result = task(_ExampleStub(None, input={"prompt": "create a Tasks table"}))

        adhoc_case = mock_run_case.call_args[0][0]
        assert adhoc_case.id == "ui/ex-1"
        assert adhoc_case.prompt == "create a Tasks table"
        assert adhoc_case.scenario == "empty-workspace"
        assert result["answer"] == "the answer"

    def test_foreign_example_without_prompt_is_skipped(self):
        registry.register_case(_make_case("db/case-1"))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "groq:test-model")
            task = client.experiments.run_experiment_calls[0]["task"]
            result = task(_ExampleStub(None, input={}))

        mock_run_case.assert_not_called()
        assert result == {"skipped": "ui example has no prompt in its input"}

    def test_example_with_unregistered_case_id_is_skipped_not_crashed(self):
        """A stale/removed case_id must not crash the task via a KeyError."""

        registry.register_case(_make_case("db/case-1"))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "groq:test-model")
            task = client.experiments.run_experiment_calls[0]["task"]
            result = task(_ExampleStub("db/does-not-exist"))

        mock_run_case.assert_not_called()
        assert result == {
            "skipped": "unknown case id 'db/does-not-exist' — run eval-sync"
        }


class TestPromptFromExampleInput:
    def test_bare_string(self):
        assert prompt_from_example_input("  make a table  ") == "make a table"

    def test_conventional_keys_take_priority(self):
        assert prompt_from_example_input({"prompt": "p", "extra": "x"}) == "p"
        assert prompt_from_example_input({"question": "q"}) == "q"

    def test_single_string_valued_dict_is_accepted(self):
        assert prompt_from_example_input({"whatever": "x"}) == "x"

    def test_ambiguous_dict_returns_none(self):
        assert prompt_from_example_input({"a": "x", "b": "y"}) is None

    def test_empty_input_returns_none(self):
        assert prompt_from_example_input({}) is None
        assert prompt_from_example_input(None) is None
        assert prompt_from_example_input("   ") is None


class TestCaseForExample:
    def test_code_owned_example_resolves_via_registry(self):
        case = _make_case("db/case-1")
        registry.register_case(case)

        resolved = case_for_example(
            {"prompt": "x"}, {"case_id": "db/case-1"}, "kuma-database", "e1"
        )

        assert resolved is case

    def test_stale_case_id_returns_skip(self):
        result = case_for_example({}, {"case_id": "db/gone"}, "kuma-database", "e1")

        assert result == {"skipped": "unknown case id 'db/gone' — run eval-sync"}

    def test_adhoc_docs_example_gets_docs_defaults(self):
        registry.register_scenario("docs-question")(lambda fx: None)

        case = case_for_example({"question": "How do I X?"}, {}, "kuma-docs", "e1")

        assert case.id == "ui/e1"
        assert case.scenario == "docs-question"
        assert case.requires_knowledge_base is True

    def test_adhoc_metadata_scenario_and_declarative_checks(self):
        registry.register_scenario("database-view-grid")(lambda fx: None)

        case = case_for_example(
            {"prompt": "add a filter"},
            {
                "scenario": "database-view-grid",
                "expected_tools": ["create_view_filter"],
                "max_iters": 5,
            },
            "kuma-database",
            "e2",
        )

        assert case.scenario == "database-view-grid"
        assert case.max_iters == 5
        output = _make_output(tool_calls=["create_view_filter"])
        checks = case.checks(case, None, output)
        assert [c.name for c in checks] == ["called create_view_filter"]
        assert checks[0].passed

    def test_adhoc_unknown_scenario_returns_skip(self):
        result = case_for_example(
            {"prompt": "x"}, {"scenario": "nope"}, "kuma-database", "e1"
        )

        assert result == {"skipped": "unknown scenario 'nope'"}

    def test_adhoc_mode_defaults_to_the_dataset_mode(self):
        registry.register_case(
            _make_case("b/case", dataset="kuma-builder", mode=AgentMode.APPLICATION)
        )
        registry.register_scenario("empty-workspace")(lambda fx: None)

        case = case_for_example({"prompt": "x"}, {}, "kuma-builder", "e1")

        assert case.mode == AgentMode.APPLICATION


class TestAdhocChecks:
    def test_docs_checks_include_keywords_when_provided(self):
        checks_fn = _adhoc_checks(
            {"expected_keywords": ["grid"]}, requires_knowledge_base=True
        )
        output = _make_output(
            tool_calls=["search_user_docs"],
            sources=["https://x"],
            answer="Use the grid view",
        )

        results = checks_fn(None, None, output)

        assert [c.name for c in results] == [
            "called search_user_docs",
            "returned at least one source URL",
            "answer mentions one of ['grid']",
        ]
        assert all(c.passed for c in results)

    def test_answer_contains_is_case_insensitive(self):
        checks_fn = _adhoc_checks(
            {"answer_contains": ["Tasks"]}, requires_knowledge_base=False
        )

        results = checks_fn(None, None, _make_output(answer="created the tasks table"))

        assert [c.name for c in results] == ["answer contains 'Tasks'"]
        assert results[0].passed

    def test_non_list_metadata_values_are_ignored(self):
        checks_fn = _adhoc_checks(
            {"expected_tools": "create_table"}, requires_knowledge_base=False
        )

        assert checks_fn(None, None, _make_output()) == []


class TestRunExperimentForUiExampleSubset:
    def test_ui_id_resolves_example_and_runs_adhoc_case(self):
        registry.register_scenario("empty-workspace")(lambda fx: None)
        example = {
            "id": "ex-9",
            "node_id": "RGF0YXNldEV4YW1wbGU6OQ==",
            "input": {"prompt": "create a Tasks table"},
            "output": {},
            "metadata": {},
        }
        client = _FakeClient(_FakeDataset([example]))

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ) as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["ui:kuma-database:ex-9"],
            )

        adhoc_case = mock_run_case.call_args[0][0]
        assert adhoc_case.id == "ui/ex-9"
        assert adhoc_case.prompt == "create a Tasks table"
        log_run = client.experiments.log_run_calls[0]
        assert log_run["dataset_example_id"] == "RGF0YXNldEV4YW1wbGU6OQ=="
        evaluation_names = [
            call["name"] for call in client.experiments.log_evaluation_calls
        ]
        assert evaluation_names == ["checklist", "passed"]
        metadata = client.experiments.create_calls[0]["experiment_metadata"]
        assert metadata["case_ids"] == ["ui:kuma-database:ex-9"]

    def test_unknown_ui_example_raises_clear_error(self):
        client = _FakeClient(_FakeDataset([]))

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            pytest.raises(ValueError, match="was not found in Phoenix dataset"),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "m", case_ids=["ui:kuma-database:gone"])

    def test_unresolvable_ui_example_is_logged_as_skipped(self):
        example = {"id": "ex-9", "input": {}, "output": {}, "metadata": {}}
        client = _FakeClient(_FakeDataset([example]))

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-database", "m", case_ids=["ui:kuma-database:ex-9"])

        mock_run_case.assert_not_called()
        assert client.experiments.log_run_calls[0]["output"] == {
            "skipped": "ui example has no prompt in its input"
        }
        assert client.experiments.log_evaluation_calls == []


class TestRunExperimentForCaseSubset:
    def test_creates_experiment_and_logs_runs_and_evaluations(self):
        registry.register_case(_make_case("db/case-1"))
        registry.register_case(_make_case("db/case-2"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            },
            {
                "id": "database/other-case",
                "node_id": "RGF0YXNldEV4YW1wbGU6Mg==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-2"},
            },
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.trace.get_tracer",
                return_value=TracerProvider().get_tracer("test"),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_assistant_tracer_provider",
                return_value=None,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.prompt_hashes",
                return_value={"kuma-system-prompt": "abc123"},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_git_info",
                return_value={"git_branch": "my-branch", "git_commit": "deadbee"},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_judge_model",
                return_value="groq:openai/gpt-oss-120b",
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            result = run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        assert len(client.experiments.create_calls) == 1
        create_kwargs = client.experiments.create_calls[0]
        assert create_kwargs["dataset_id"] == "ds-1"
        assert create_kwargs["dataset_version_id"] == "v1"
        assert create_kwargs["repetitions"] == 1
        assert create_kwargs["experiment_metadata"] == {
            "model": "groq:test-model",
            "harness_version": 7,
            "evaluator_source_hash": gitinfo.get_evaluator_source_hash(),
            "runner_run_id": None,
            "model_settings": _expected_model_settings("groq:test-model"),
            "judge_model": "groq:openai/gpt-oss-120b",
            "case_ids": ["db/case-1"],
            "prompts": {"kuma-system-prompt": "abc123"},
            "git_branch": "my-branch",
            "git_commit": "deadbee",
        }

        assert len(client.experiments.log_run_calls) == 1
        run_kwargs = client.experiments.log_run_calls[0]
        # Regression: the server's log_run wants the example's GlobalID
        # (node_id), not the custom sync-time id, which lives in "id".
        assert run_kwargs["dataset_example_id"] == "RGF0YXNldEV4YW1wbGU6MQ=="
        assert run_kwargs["dataset_example_id"] != "database/creates-simple-table"
        assert run_kwargs["repetition_number"] == 1
        assert run_kwargs["experiment_id"] == "exp-2"

        trace_id = run_kwargs["trace_id"]
        assert isinstance(trace_id, str)
        assert len(trace_id) == 32
        int(trace_id, 16)

        assert len(client.experiments.log_evaluation_calls) == 2
        eval_names = {c["name"] for c in client.experiments.log_evaluation_calls}
        assert eval_names == {"checklist", "passed"}
        for evaluation in client.experiments.log_evaluation_calls:
            assert evaluation["experiment_run_id"] == "run-1"

        # Result is the re-fetched experiment, not the create() snapshot.
        assert len(client.experiments.get_experiment_calls) == 1
        assert client.experiments.get_experiment_calls[0]["experiment_id"] == "exp-2"
        assert result == {"experiment_id": "exp-2", "dataset_id": "ds-1"}

    def test_uses_assistant_tracer_provider_when_available(self):
        """Root spans nest under the agent's own spans, not a throwaway tracer."""

        registry.register_case(_make_case("db/case-1"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)
        assistant_provider = TracerProvider()

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_assistant_tracer_provider",
                return_value=assistant_provider,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.trace.get_tracer"
            ) as mock_global_get_tracer,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        mock_global_get_tracer.assert_not_called()
        trace_id = client.experiments.log_run_calls[0]["trace_id"]
        assert isinstance(trace_id, str)
        assert len(trace_id) == 32
        int(trace_id, 16)

    def test_task_root_span_carries_openinference_attributes(self):
        """Phoenix renders kind/input/output/status from these — a bare span
        shows as "unknown" with empty columns."""

        registry.register_case(_make_case("db/case-1", prompt="make a table"))
        examples = [
            {
                "id": "db/case-1",
                "node_id": "node-1",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            }
        ]
        client = _FakeClient(_FakeDataset(examples))
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_assistant_tracer_provider",
                return_value=provider,
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        span = exporter.get_finished_spans()[0]
        assert span.name == "Task: db/case-1"
        assert span.attributes["openinference.span.kind"] == "CHAIN"
        assert span.attributes["input.value"] == "make a table"
        assert "the answer" in span.attributes["output.value"]
        assert span.status.status_code.name == "OK"

    def test_runs_multiple_repetitions(self):
        registry.register_case(_make_case("db/case-1"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"], runs=3
            )

        assert len(client.experiments.log_run_calls) == 3
        assert [c["repetition_number"] for c in client.experiments.log_run_calls] == [
            1,
            2,
            3,
        ]

    def test_kb_gated_case_in_subset_is_skipped(self):
        registry.register_case(_make_case("kb/case-1", requires_knowledge_base=True))
        examples = [
            {
                "id": "knowledge-base/answers-from-docs",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "kb/case-1"},
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case,
        ):
            mock_kb_cls.return_value.can_search.return_value = False

            run_experiment_for(
                "kuma-knowledge-base", "groq:test-model", case_ids=["kb/case-1"]
            )

        mock_run_case.assert_not_called()
        logged_output = client.experiments.log_run_calls[0]["output"]
        assert logged_output == {"skipped": "knowledge base unavailable"}
        # Regression: a skipped case must not be scored, poisoning aggregates.
        assert client.experiments.log_evaluation_calls == []

    def test_dataset_example_id_falls_back_to_id_when_node_id_absent(self):
        """Older/unsynced servers may not deliver a ``node_id`` at all."""

        registry.register_case(_make_case("db/case-1"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        run_kwargs = client.experiments.log_run_calls[0]
        assert run_kwargs["dataset_example_id"] == "database/creates-simple-table"

    def test_foreign_example_in_dataset_does_not_break_case_lookup(self):
        """A UI-added example with no case_id must not crash building the lookup."""

        registry.register_case(_make_case("db/case-1"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            },
            {
                "id": "ui-added-id",
                "node_id": "ui-added-id",
                "input": {"prompt": "a UI question"},
                "output": {},
                "metadata": {},
            },
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        assert len(client.experiments.log_run_calls) == 1

    def test_unknown_case_id_raises_clear_error(self):
        registry.register_case(_make_case("db/case-1"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch("baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"),
        ):
            with pytest.raises(ValueError, match="just b eval-sync"):
                run_experiment_for(
                    "kuma-database", "groq:test-model", case_ids=["db/case-missing"]
                )

    def test_logs_answer_quality_evaluation_for_docs_case(self):
        registry.register_case(
            _make_case(
                "docs/case-1",
                dataset="kuma-docs",
                requires_knowledge_base=True,
                prompt="How do I share a view?",
            )
        )
        examples = [
            {
                "id": "docs/case-1",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {
                    "case_id": "docs/case-1",
                    "requires_knowledge_base": True,
                    "expected_keywords": ["share"],
                },
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)
        verdict = JudgeVerdict(score=0.9, explanation="Good and grounded.")

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(answer="Use the share button."), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.judge_docs_answer",
                return_value=verdict,
            ) as mock_judge,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-docs", "groq:test-model", case_ids=["docs/case-1"])

        mock_judge.assert_called_once()
        eval_names = {c["name"] for c in client.experiments.log_evaluation_calls}
        assert eval_names == {"checklist", "passed", "answer_quality"}
        aq_call = next(
            c
            for c in client.experiments.log_evaluation_calls
            if c["name"] == "answer_quality"
        )
        assert aq_call["score"] == 0.9
        assert aq_call["explanation"] == "Good and grounded."

    def test_reference_answer_from_example_output_passed_to_judge(self):
        """The subset path must bind the example's `output`, same as `run_experiment`."""

        registry.register_case(
            _make_case(
                "docs/case-1",
                dataset="kuma-docs",
                requires_knowledge_base=True,
                prompt="How do I share a view?",
            )
        )
        examples = [
            {
                "id": "docs/case-1",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {"reference_answer": "Use the share button."},
                "metadata": {
                    "case_id": "docs/case-1",
                    "requires_knowledge_base": True,
                    "expected_keywords": ["share"],
                },
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)
        verdict = JudgeVerdict(score=0.9, explanation="Matches the reference.")

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(answer="Use the share button."), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.judge_docs_answer",
                return_value=verdict,
            ) as mock_judge,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for("kuma-docs", "groq:test-model", case_ids=["docs/case-1"])

        mock_judge.assert_called_once_with(
            question="How do I share a view?",
            answer="Use the share button.",
            sources=[],
            keywords=["share"],
            reference_answer="Use the share button.",
        )

    def test_non_docs_case_in_subset_does_not_log_answer_quality(self):
        registry.register_case(_make_case("db/case-1"))
        examples = [
            {
                "id": "database/creates-simple-table",
                "node_id": "RGF0YXNldEV4YW1wbGU6MQ==",
                "input": {},
                "output": {},
                "metadata": {"case_id": "db/case-1"},
            }
        ]
        dataset = _FakeDataset(examples)
        client = _FakeClient(dataset)

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.judge_docs_answer"
            ) as mock_judge,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        mock_judge.assert_not_called()
        eval_names = {c["name"] for c in client.experiments.log_evaluation_calls}
        assert eval_names == {"checklist", "passed"}


@pytest.mark.django_db
class TestAssistantEvalRunCommand:
    def test_requires_dataset_or_case(self):
        with pytest.raises(CommandError, match="--dataset is required"):
            call_command("assistant_eval_run")

    def test_dataset_arg_runs_full_dataset(self):
        with (
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "setup_instrumentation"
            ) as mock_setup,
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "run_experiment_for",
                return_value={"experiment_id": "exp-1", "dataset_id": "ds-1"},
            ) as mock_run,
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "get_phoenix_client"
            ) as mock_client,
        ):
            mock_client.return_value.experiments.get_experiment_url.return_value = (
                "http://phoenix/x"
            )

            call_command("assistant_eval_run", "--dataset", "kuma-database")

        mock_setup.assert_called_once()
        mock_run.assert_called_once_with(
            dataset_name="kuma-database",
            model=DEFAULT_EVAL_MODEL,
            case_ids=None,
            runs=1,
            experiment_name=None,
            prompt_overrides=None,
            control=ANY,
        )

    def test_model_runs_and_name_are_forwarded(self):
        with (
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "setup_instrumentation"
            ),
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "run_experiment_for",
                return_value={"id": "exp-2", "dataset_id": "ds-1"},
            ) as mock_run,
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "get_phoenix_client"
            ),
        ):
            call_command(
                "assistant_eval_run",
                "--dataset",
                "kuma-database",
                "--model",
                "openai:gpt-5-mini",
                "--runs",
                "3",
                "--name",
                "my-experiment",
            )

        mock_run.assert_called_once_with(
            dataset_name="kuma-database",
            model="openai:gpt-5-mini",
            case_ids=None,
            runs=3,
            experiment_name="my-experiment",
            prompt_overrides=None,
            control=ANY,
        )

    def test_case_repeatable_and_resolves_dataset_from_registry(self):
        registry.register_case(_make_case("db/case-1", dataset="kuma-database"))
        registry.register_case(_make_case("db/case-2", dataset="kuma-database"))

        with (
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "setup_instrumentation"
            ),
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "run_experiment_for",
                return_value={"id": "exp-2", "dataset_id": "ds-1"},
            ) as mock_run,
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "get_phoenix_client"
            ),
        ):
            call_command(
                "assistant_eval_run",
                "--case",
                "db/case-1",
                "--case",
                "db/case-2",
            )

        mock_run.assert_called_once_with(
            dataset_name="kuma-database",
            model=DEFAULT_EVAL_MODEL,
            case_ids=["db/case-1", "db/case-2"],
            runs=1,
            experiment_name=None,
            prompt_overrides=None,
            control=ANY,
        )

    def test_case_ids_spanning_multiple_datasets_without_dataset_raises(self):
        registry.register_case(_make_case("db/case-1", dataset="kuma-database"))
        registry.register_case(_make_case("kb/case-1", dataset="kuma-knowledge-base"))

        with (
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "setup_instrumentation"
            ),
            pytest.raises(CommandError, match="multiple datasets"),
        ):
            call_command(
                "assistant_eval_run",
                "--case",
                "db/case-1",
                "--case",
                "kb/case-1",
            )

    def test_explicit_dataset_overrides_case_lookup(self):
        registry.register_case(_make_case("db/case-1", dataset="kuma-database"))

        with (
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "setup_instrumentation"
            ),
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "run_experiment_for",
                return_value={"id": "exp-2", "dataset_id": "ds-1"},
            ) as mock_run,
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "get_phoenix_client"
            ),
        ):
            call_command(
                "assistant_eval_run",
                "--dataset",
                "explicit-dataset",
                "--case",
                "db/case-1",
            )

        mock_run.assert_called_once_with(
            dataset_name="explicit-dataset",
            model=DEFAULT_EVAL_MODEL,
            case_ids=["db/case-1"],
            runs=1,
            experiment_name=None,
            prompt_overrides=None,
            control=ANY,
        )

    def test_input_token_budget_is_forwarded(self):
        with (
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "setup_instrumentation"
            ),
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "run_experiment_for",
                return_value={"id": "exp-1", "dataset_id": "ds-1"},
            ) as mock_run,
            patch(
                "baserow_enterprise.management.commands.assistant_eval_run."
                "get_phoenix_client"
            ),
        ):
            call_command(
                "assistant_eval_run",
                "--dataset",
                "kuma-database",
                "--max-input-tokens",
                "5000",
            )

        assert mock_run.call_args.kwargs["control"].max_input_tokens == 5000


class _FakePromptVersion:
    def __init__(self, text: str):
        self._template = {"messages": [{"role": "system", "content": text}]}


class _FakePromptsAPI:
    def __init__(self, texts: dict):
        self._texts = texts
        self.get_calls: list[dict] = []

    def get(self, **kwargs):
        self.get_calls.append(kwargs)
        return _FakePromptVersion(self._texts[kwargs["prompt_identifier"]])


class TestPromptOverrides:
    def test_fetch_unknown_prompt_name_raises(self):
        client = _FakeClient(_FakeDataset([]))

        with pytest.raises(ValueError, match="Unknown assistant prompt"):
            _fetch_prompt_overrides(client, ["nope"])

    def test_fetch_reads_latest_phoenix_version_text(self):
        client = _FakeClient(_FakeDataset([]))
        client.prompts = _FakePromptsAPI({"kuma-system-prompt": "edited text"})

        texts = _fetch_prompt_overrides(client, ["kuma-system-prompt"])

        assert texts == {"kuma-system-prompt": "edited text"}
        assert client.prompts.get_calls == [{"prompt_identifier": "kuma-system-prompt"}]

    def test_fetch_with_no_names_is_empty(self):
        assert _fetch_prompt_overrides(_FakeClient(_FakeDataset([])), None) == {}

    def test_metadata_stamps_effective_hash_and_override_list(self):
        with (
            patch(
                "baserow_enterprise.assistant.evals.run.prompt_hashes",
                return_value={"kuma-system-prompt": "codehash1234"},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_git_info",
                return_value={},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_judge_model",
                return_value="judge",
            ),
        ):
            metadata = _experiment_metadata(
                "groq:test-model", {"kuma-system-prompt": "edited text"}
            )

        assert metadata["prompts"]["kuma-system-prompt"] != "codehash1234"
        assert len(metadata["prompts"]["kuma-system-prompt"]) == 12
        assert metadata["prompt_overrides"] == ["kuma-system-prompt"]

    def test_metadata_has_no_override_list_without_overrides(self):
        with (
            patch(
                "baserow_enterprise.assistant.evals.run.prompt_hashes",
                return_value={"kuma-system-prompt": "codehash1234"},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_git_info",
                return_value={},
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.get_judge_model",
                return_value="judge",
            ),
        ):
            metadata = _experiment_metadata("groq:test-model")

        assert "prompt_overrides" not in metadata
        assert metadata["prompts"] == {"kuma-system-prompt": "codehash1234"}

    def test_run_case_for_experiment_applies_prompt_overrides(self):
        case = _make_case("db/case-1")
        applied: list[dict] = []

        from contextlib import contextmanager

        @contextmanager
        def _spy(prompt_texts):
            applied.append(prompt_texts)
            yield

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.override_assistant_prompts",
                _spy,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
        ):
            run_case_for_experiment(
                case,
                "groq:test-model",
                kb_available=True,
                prompt_texts={"kuma-system-prompt": "edited"},
            )

        assert applied == [{"kuma-system-prompt": "edited"}]

    def test_full_dataset_run_fetches_overrides_and_stamps_metadata(self):
        registry.register_case(_make_case("db/case-1"))
        dataset = _FakeDataset([])
        client = _FakeClient(dataset)
        client.prompts = _FakePromptsAPI({"kuma-system-prompt": "edited text"})

        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
        ):
            mock_kb_cls.return_value.can_search.return_value = True

            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                prompt_overrides=["kuma-system-prompt"],
            )

        metadata = client.experiments.run_experiment_calls[0]["experiment_metadata"]
        assert metadata["prompt_overrides"] == ["kuma-system-prompt"]


@contextmanager
def _subset_env(client, run_case_result=None, run_case_side_effect=None):
    """The patch stack the subset progress tests share."""

    run_case_patch = (
        patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            side_effect=run_case_side_effect,
        )
        if run_case_side_effect
        else patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            return_value=run_case_result or (_make_output(), []),
        )
    )
    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            )
        )
        kb = stack.enter_context(
            patch("baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler")
        )
        kb.return_value.can_search.return_value = True
        stack.enter_context(run_case_patch)
        stack.enter_context(
            patch(
                "baserow_enterprise.assistant.evals.run.trace.get_tracer",
                return_value=TracerProvider().get_tracer("test"),
            )
        )
        stack.enter_context(
            patch(
                "baserow_enterprise.assistant.evals.run.get_assistant_tracer_provider",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "baserow_enterprise.assistant.evals.run.prompt_hashes", return_value={}
            )
        )
        stack.enter_context(
            patch(
                "baserow_enterprise.assistant.evals.run.get_git_info", return_value={}
            )
        )
        stack.enter_context(
            patch(
                "baserow_enterprise.assistant.evals.run.get_judge_model",
                return_value="groq:openai/gpt-oss-120b",
            )
        )
        yield


def _example(case_id: str, index: int) -> dict:
    return {
        "id": f"example-{index}",
        "node_id": f"node-{index}",
        "input": {},
        "output": {},
        "metadata": {"case_id": case_id},
    }


def _two_case_client() -> "_FakeClient":
    for case_id in ("db/case-1", "db/case-2"):
        registry.register_case(_make_case(case_id))
    return _FakeClient(
        _FakeDataset([_example("db/case-1", 1), _example("db/case-2", 2)])
    )


class TestSubsetProgressAndStop:
    def test_counts_every_case_repetition(self):
        client = _two_case_client()
        control = RunControl()

        with _subset_env(client):
            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["db/case-1", "db/case-2"],
                runs=3,
                control=control,
            )

        assert control.total == 6, "2 cases x 3 repetitions"
        assert control.completed == 6

    def test_stopping_halts_before_the_next_case(self):
        client = _two_case_client()
        control = RunControl()

        def stop_after_first(*args, **kwargs):
            control.stop()
            return (_make_output(), [])

        with _subset_env(client, run_case_side_effect=stop_after_first):
            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["db/case-1", "db/case-2"],
                runs=1,
                control=control,
            )

        assert control.total == 2
        assert control.completed == 1, "the second case never ran"
        assert len(client.experiments.log_run_calls) == 1

    def test_reaching_the_input_token_budget_stops_the_run(self):
        client = _two_case_client()
        control = RunControl(max_input_tokens=100)
        output = _make_output(usage=EvalUsage(input_tokens=150))

        with _subset_env(client, run_case_result=(output, [])):
            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["db/case-1", "db/case-2"],
                runs=1,
                control=control,
            )

        assert control.input_tokens == 150
        assert control.over_budget
        assert control.completed == 1, "the second case never ran"


class TestFullDatasetProgressAndStop:
    def _task_for(self, client, control, examples, runs=1):
        with (
            patch(
                "baserow_enterprise.assistant.evals.run.get_phoenix_client",
                return_value=client,
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
        ):
            mock_kb_cls.return_value.can_search.return_value = True
            run_experiment_for(
                "kuma-database", "groq:test-model", runs=runs, control=control
            )
        return client.experiments.run_experiment_calls[0]["task"]

    def test_total_is_examples_times_repetitions(self):
        registry.register_case(_make_case("db/case-1"))
        client = _FakeClient(_FakeDataset([object(), object(), object()]))
        control = RunControl()

        self._task_for(client, control, [], runs=4)

        assert control.total == 12

    def test_repetitions_of_one_example_each_count_once(self):
        registry.register_case(_make_case("db/case-1"))
        client = _FakeClient(_FakeDataset([object()]))
        control = RunControl()
        task = self._task_for(client, control, [], runs=3)

        example = _ExampleStub("db/case-1", example_id="ex-repeated")
        with (
            patch(
                "baserow_enterprise.assistant.evals.run.run_case",
                return_value=(_make_output(), []),
            ),
            patch(
                "baserow_enterprise.assistant.evals.run.KnowledgeBaseHandler"
            ) as mock_kb_cls,
        ):
            mock_kb_cls.return_value.can_search.return_value = True
            for _repetition in range(3):
                task(example)

        assert control.total == 3
        assert control.completed == 3

    def test_a_stopped_run_skips_the_case_without_calling_the_agent(self):
        registry.register_case(_make_case("db/case-1"))
        client = _FakeClient(_FakeDataset([object()]))
        control = RunControl()
        task = self._task_for(client, control, [], runs=1)
        control.stop()

        with patch("baserow_enterprise.assistant.evals.run.run_case") as mock_run_case:
            result = task(_ExampleStub("db/case-1"))

        mock_run_case.assert_not_called()
        assert result == {"skipped": "run stopped"}
        assert control.completed == 0


class TestTimeoutIsRecordedNotRaised:
    def test_cleanup_failure_aborts_the_subset_instead_of_scoring_a_timeout(self):
        client = _two_case_client()
        control = RunControl()
        calls = []

        def fail_cleanup(case, *args, **kwargs):
            calls.append(case.id)
            raise EvalCaseCleanupError("Restart the eval runner")

        with _subset_env(client, run_case_side_effect=fail_cleanup):
            with pytest.raises(EvalCaseCleanupError):
                run_experiment_for(
                    "kuma-database",
                    "groq:test-model",
                    case_ids=["db/case-1", "db/case-2"],
                    control=control,
                )

        assert calls == ["db/case-1"]
        assert control.completed == 0
        assert client.experiments.log_run_calls == []

    def test_cleanup_failure_skips_remaining_cases_and_reaches_the_runner(self):
        client = _two_case_client()
        control = RunControl()
        calls = []

        def fail_cleanup(case, *args, **kwargs):
            calls.append(case.id)
            raise EvalCaseCleanupError("Restart the eval runner")

        def process_cases(**kwargs):
            task = kwargs["task"]
            with pytest.raises(EvalCaseCleanupError):
                task(_ExampleStub("db/case-1"))
            assert task(_ExampleStub("db/case-2")) == {"skipped": "run stopped"}
            return {"experiment_id": "exp-1", "dataset_id": "ds-1"}

        with (
            _subset_env(client, run_case_side_effect=fail_cleanup),
            patch.object(client.experiments, "run_experiment", process_cases),
            pytest.raises(EvalCaseCleanupError, match="Restart the eval runner"),
        ):
            run_experiment_for("kuma-database", "groq:test-model", control=control)

        assert calls == ["db/case-1"]
        assert control.stopping
        assert control.completed == 0

    def test_a_timed_out_case_scores_zero_and_is_marked(self):
        case = _make_case("db/hangs")

        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            side_effect=EvalCaseTimeout("db/hangs exceeded 120s and was cancelled"),
        ):
            result = run_case_for_experiment(case, "groq:test-model", True)

        assert result["timed_out"] is True
        assert result["request_count"] is None
        assert result["tool_error_count"] is None
        assert result["score"] == 0.0
        assert result["passed"] is False
        assert result["checks"] == [
            {
                "name": "completed_within_timeout",
                "passed": False,
                "hint": "db/hangs exceeded 120s and was cancelled",
            }
        ]
        # Not a skip: a hang must count against the model in aggregates.
        assert "skipped" not in result
        assert checklist(result) == {
            "score": 0.0,
            "explanation": (
                "✗ completed_within_timeout — db/hangs exceeded 120s and was cancelled"
            ),
        }
        assert passed(result) is False

    def test_it_does_not_ask_the_judge_to_grade_an_empty_answer(self):
        case = _make_case("docs/hangs", requires_knowledge_base=True)

        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            side_effect=EvalCaseTimeout("docs/hangs exceeded 120s and was cancelled"),
        ):
            result = run_case_for_experiment(case, "groq:test-model", True)

        assert result["judge_docs"] is False
        assert result["answer"] == ""

    def test_the_remaining_cases_still_run_after_one_times_out(self):
        client = _two_case_client()
        control = RunControl()
        calls = []

        def hang_on_the_first(case, *args, **kwargs):
            calls.append(case.id)
            if len(calls) == 1:
                raise EvalCaseTimeout(f"{case.id} exceeded 120s and was cancelled")
            return (_make_output(), [])

        with _subset_env(client, run_case_side_effect=hang_on_the_first):
            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["db/case-1", "db/case-2"],
                control=control,
            )

        assert calls == ["db/case-1", "db/case-2"], "the run stopped at the timeout"
        assert control.completed == 2
        assert len(client.experiments.log_run_calls) == 2


class TestModelFailureIsRecordedNotRaised:
    @pytest.mark.parametrize(
        "error_type", [UsageLimitExceeded, UnexpectedModelBehavior]
    )
    def test_failure_is_scored_without_inventing_unavailable_counts(self, error_type):
        case = _make_case("docs/exhausted", requires_knowledge_base=True)
        error = error_type("The next request would exceed the request_limit of 15")
        reason = str(error)
        with patch(
            "baserow_enterprise.assistant.evals.run.run_case",
            side_effect=EvalCaseModelError(error),
        ):
            result = run_case_for_experiment(case, "groq:test-model", True)

        assert result["usage_limit_exceeded"] is (error_type is UsageLimitExceeded)
        assert result["passed"] is False
        assert result["score"] == 0.0
        assert result["judge_docs"] is False
        assert result["execution_error"] == reason
        assert result["tool_error_count"] is None
        assert result["request_count"] is None
        assert result["duration_s"] >= 0
        assert result["checks"] == [
            {
                "name": (
                    "completed_within_request_limit"
                    if error_type is UsageLimitExceeded
                    else "completed_without_execution_error"
                ),
                "passed": False,
                "hint": reason,
            }
        ]
        assert "skipped" not in result

    @pytest.mark.parametrize(
        "error_type", [UsageLimitExceeded, UnexpectedModelBehavior]
    )
    def test_subset_records_error_trace_and_continues_without_retrying(
        self, error_type
    ):
        client = _two_case_client()
        control = RunControl()
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        calls = []

        def exhaust_first(case, *args, **kwargs):
            calls.append((case.id, case.max_iters))
            if len(calls) == 1:
                raise EvalCaseModelError(
                    error_type("request or tool retry limit exceeded")
                )
            return _make_output(), []

        with (
            _subset_env(client, run_case_side_effect=exhaust_first),
            patch(
                "baserow_enterprise.assistant.evals.run.get_assistant_tracer_provider",
                return_value=provider,
            ),
        ):
            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["db/case-1", "db/case-2"],
                control=control,
            )

        assert calls == [("db/case-1", 15), ("db/case-2", 15)]
        assert control.completed == 2
        first, second = client.experiments.log_run_calls
        assert first["output"]["score"] == 0
        assert second["output"]["passed"] is True
        spans = {s.name: s for s in exporter.get_finished_spans()}
        failed_span = spans["Task: db/case-1"]
        assert failed_span.status.status_code == StatusCode.ERROR
        assert any(event.name == "exception" for event in failed_span.events)
        assert first["trace_id"] == format(failed_span.context.trace_id, "032x")
        assert spans["Task: db/case-2"].status.status_code == StatusCode.OK


class TestExecutionErrorsRemainUngraded:
    @pytest.mark.parametrize(
        "error",
        [
            UserError("Missing API key"),
            ModelHTTPError(404, "unknown-model"),
            OperationalError("Database connection lost"),
            RuntimeError("Unexpected tool failure"),
            AttributeError("A case check failed"),
            UsageLimitExceeded("Raised outside the agent run"),
            UnexpectedModelBehavior("Raised outside the agent run"),
        ],
        ids=["config", "provider", "database", "tool", "check", "usage", "model"],
    )
    def test_unclassified_errors_propagate_instead_of_becoming_scores(self, error):
        with (
            patch("baserow_enterprise.assistant.evals.run.run_case", side_effect=error),
            pytest.raises(type(error)) as raised,
        ):
            run_case_for_experiment(_make_case("db/error"), "groq:test-model", True)

        assert raised.value is error

    def test_real_phoenix_records_errors_once_without_scoring_them(self):
        client = _two_case_client()
        dataset_info = {"id": "ds-1", "name": "kuma-database"}
        examples_data = {
            "version_id": "v1",
            "examples": client.datasets._dataset.examples,
        }
        client.datasets._dataset = Dataset(dataset_info, examples_data)
        experiment = {
            "id": "exp-1",
            "dataset_id": "ds-1",
            "dataset_version_id": "v1",
            "project_name": None,
            "metadata": {},
        }
        saved_runs, evaluations, calls, log_records = {}, [], [], []
        control = RunControl()
        error = OperationalError("Database connection lost")

        def respond(request):
            path = request.url.path
            if request.method == "POST":
                body = json.loads(request.content)
                if path.endswith("/runs"):
                    node_id = body["dataset_example_id"]
                    data = saved_runs[node_id] = {**body, "id": f"run-{node_id}"}
                elif path.endswith("/experiment_evaluations"):
                    evaluations.append(body)
                    data = {"id": f"evaluation-{len(evaluations)}"}
                elif path.endswith("/experiments"):
                    data = experiment
                else:
                    raise AssertionError(f"Unexpected request: {request.method} {path}")
            elif path.endswith("/runs"):
                data = list(saved_runs.values())
            elif path.endswith("/examples"):
                data = examples_data
            elif path.endswith("/datasets/ds-1"):
                data = dataset_info
            elif path.endswith("/experiments/exp-1"):
                data = experiment
            else:
                raise AssertionError(f"Unexpected request: {request.method} {path}")
            return httpx.Response(200, json={"data": data})

        def fail_first(case, *args, **kwargs):
            calls.append(case.id)
            if case.id == "db/case-1":
                raise error
            return _make_output(), [CheckResult("saved state is correct", True)]

        with (
            httpx.Client(
                base_url="http://phoenix.test/",
                transport=httpx.MockTransport(respond),
            ) as http_client,
            _subset_env(client, run_case_side_effect=fail_first),
            patch(
                "phoenix.client.resources.experiments._get_tracer",
                return_value=(TracerProvider().get_tracer("test"), Resource.create({})),
            ),
            ExitStack() as stack,
        ):
            client.experiments = Experiments(http_client)
            sink = logger.add(lambda message: log_records.append(message.record))
            stack.callback(logger.remove, sink)
            result = run_experiment_for(
                "kuma-database", "groq:test-model", control=control
            )

        assert calls == ["db/case-1", "db/case-2"]
        assert control.total == 2
        assert control.completed == 1
        assert result["task_runs"] == list(saved_runs.values())
        assert saved_runs["node-1"]["output"] is None
        assert saved_runs["node-1"]["error"] == repr(error)
        failed_annotations = [
            annotation
            for annotation in evaluations
            if annotation["experiment_run_id"] == "run-node-1"
        ]
        assert {annotation["name"] for annotation in failed_annotations} == {
            "checklist",
            "passed",
            "answer_quality",
        }
        assert all(
            annotation["error"] is None and annotation["result"] == {}
            for annotation in failed_annotations
        )
        assert saved_runs["node-2"]["output"]["passed"] is True
        (logged_error,) = [record for record in log_records if record["exception"]]
        assert "db/case-1" in logged_error["message"]
        assert logged_error["exception"].value is error

    def test_subset_records_an_error_run_without_scores_and_stops(self):
        client = _two_case_client()
        control = RunControl()
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        error = AttributeError("A case check failed")
        calls = []

        def fail_check(case, *args, **kwargs):
            calls.append(case.id)
            raise error

        with (
            _subset_env(client, run_case_side_effect=fail_check),
            patch(
                "baserow_enterprise.assistant.evals.run.get_assistant_tracer_provider",
                return_value=provider,
            ),
            pytest.raises(AttributeError) as raised,
        ):
            run_experiment_for(
                "kuma-database",
                "groq:test-model",
                case_ids=["db/case-1", "db/case-2"],
                control=control,
            )

        assert raised.value is error
        assert calls == ["db/case-1"]
        assert control.completed == 0
        assert client.experiments.log_evaluation_calls == []
        (logged,) = client.experiments.log_run_calls
        assert logged["output"] is None
        assert logged["error"] == repr(error)
        assert logged["repetition_number"] == 1
        assert logged["end_time"] >= logged["start_time"]
        (span,) = exporter.get_finished_spans()
        assert span.status.status_code == StatusCode.ERROR
        assert any(event.name == "exception" for event in span.events)
        assert logged["trace_id"] == format(span.context.trace_id, "032x")

    def test_error_recording_failure_does_not_replace_the_original_error(self):
        client = _two_case_client()
        error = AttributeError("A case check failed")

        with (
            _subset_env(client, run_case_side_effect=error),
            patch.object(
                client.experiments, "log_run", side_effect=RuntimeError("Phoenix down")
            ),
            pytest.raises(AttributeError) as raised,
        ):
            run_experiment_for(
                "kuma-database", "groq:test-model", case_ids=["db/case-1"]
            )

        assert raised.value is error
        assert client.experiments.log_evaluation_calls == []
