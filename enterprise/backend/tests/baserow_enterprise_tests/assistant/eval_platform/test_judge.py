from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command

import pytest

from baserow_enterprise.assistant.evals.judge import (
    DEFAULT_JUDGE_MODEL,
    JUDGE_SETTINGS,
    JudgeVerdict,
    RubricVerdict,
    get_judge_model,
    judge_docs_answer,
    judge_rubric,
)


def test_rubric_judge_reads_the_conversation_with_its_tool_results(monkeypatch):
    monkeypatch.setenv("BASEROW_EVAL_JUDGE_MODEL", "groq:test-judge-model")
    verdict = RubricVerdict(passed=False, explanation="Claims the rows exist.")
    tool = "create_rows_in_table_9"
    messages = [
        {"role": "user", "type": "UserPromptPart", "content": "Add three rows."},
        {
            "role": "assistant",
            "type": "ToolCallPart",
            "tool_name": tool,
            "args": {"rows": ["x" * 3000]},
        },
        {
            "role": "user",
            "type": "ToolReturnPart",
            "tool_name": tool,
            "content": {"error": "The table is locked."},
        },
        {"role": "assistant", "type": "ThinkingPart", "content": "Hidden."},
        {"role": "assistant", "type": "TextPart", "content": "Done, 3 rows added."},
    ]

    with patch(
        "baserow_enterprise.assistant.evals.judge.rubric_judge.run_sync",
        return_value=MagicMock(output=verdict),
    ) as mock_run_sync:
        result = judge_rubric(messages, "Says the rows were not added.")

    assert result is verdict
    assert mock_run_sync.call_args.kwargs["model"] == "groq:test-judge-model"
    prompt = mock_run_sync.call_args.args[0]
    assert "Rubric: Says the rows were not added." in prompt
    assert "User: Add three rows." in prompt
    assert f'Tool result ({tool}): {{"error": "The table is locked."}}' in prompt
    assert "Assistant: Done, 3 rows added." in prompt
    assert "Hidden." not in prompt
    assert "x" * 1600 not in prompt, "long tool arguments are cut"


class TestGetJudgeModel:
    def test_defaults_to_groq_gpt_oss_120b(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_JUDGE_MODEL", raising=False)

        assert get_judge_model() == "groq:openai/gpt-oss-120b"
        assert get_judge_model() == DEFAULT_JUDGE_MODEL

    def test_reads_env_override(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_JUDGE_MODEL", "openai:gpt-5-mini")

        assert get_judge_model() == "openai:gpt-5-mini"


class TestJudgeVerdict:
    def test_accepts_score_in_range(self):
        verdict = JudgeVerdict(score=0.5, explanation="ok")

        assert verdict.score == 0.5
        assert verdict.explanation == "ok"

    def test_rejects_score_above_one(self):
        with pytest.raises(ValueError):
            JudgeVerdict(score=1.5, explanation="ok")

    def test_rejects_score_below_zero(self):
        with pytest.raises(ValueError):
            JudgeVerdict(score=-0.1, explanation="ok")


class TestJudgeDocsAnswer:
    def test_runs_agent_with_judge_model_and_returns_verdict(self, monkeypatch):
        monkeypatch.setenv("BASEROW_EVAL_JUDGE_MODEL", "groq:test-judge-model")
        verdict = JudgeVerdict(score=0.8, explanation="Mostly correct.")

        with patch(
            "baserow_enterprise.assistant.evals.judge.docs_answer_judge.run_sync",
            return_value=MagicMock(output=verdict),
        ) as mock_run_sync:
            result = judge_docs_answer(
                question="How do I share a view?",
                answer="Use the share button.",
                sources=["https://baserow.io/docs/x"],
                keywords=["share", "public"],
            )

        assert result is verdict
        mock_run_sync.assert_called_once()
        call_args, call_kwargs = mock_run_sync.call_args
        assert call_kwargs["model"] == "groq:test-judge-model"
        assert call_kwargs["model_settings"] == JUDGE_SETTINGS
        prompt = call_args[0]
        assert "How do I share a view?" in prompt
        assert "Use the share button." in prompt
        assert "https://baserow.io/docs/x" in prompt
        assert "share" in prompt

    def test_includes_reference_answer_when_given(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_JUDGE_MODEL", raising=False)
        verdict = JudgeVerdict(score=0.9, explanation="Matches the reference.")

        with patch(
            "baserow_enterprise.assistant.evals.judge.docs_answer_judge.run_sync",
            return_value=MagicMock(output=verdict),
        ) as mock_run_sync:
            judge_docs_answer(
                question="How do I compute a date diff?",
                answer="Use date_diff('day', [Start], [End]).",
                sources=[],
                keywords=["date_diff"],
                reference_answer="Use the date_diff function.",
            )

        prompt = mock_run_sync.call_args[0][0]
        assert "Use the date_diff function." in prompt
        assert "reference" in prompt.lower()

    def test_omits_reference_section_when_not_given(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_JUDGE_MODEL", raising=False)
        verdict = JudgeVerdict(score=0.5, explanation="ok")

        with patch(
            "baserow_enterprise.assistant.evals.judge.docs_answer_judge.run_sync",
            return_value=MagicMock(output=verdict),
        ) as mock_run_sync:
            judge_docs_answer(question="q", answer="a", sources=[], keywords=[])

        prompt = mock_run_sync.call_args[0][0]
        assert "reference" not in prompt.lower()

    def test_propagates_agent_exceptions(self, monkeypatch):
        monkeypatch.delenv("BASEROW_EVAL_JUDGE_MODEL", raising=False)

        with patch(
            "baserow_enterprise.assistant.evals.judge.docs_answer_judge.run_sync",
            side_effect=RuntimeError("boom"),
        ):
            with pytest.raises(RuntimeError, match="boom"):
                judge_docs_answer(question="q", answer="a", sources=[], keywords=[])


def test_calibration_reports_agreement_with_the_labels():
    always_passes = RubricVerdict(passed=True, explanation="Looks fine.")
    out = StringIO()

    with patch(
        "baserow_enterprise.assistant.evals.rubric_calibration.judge_rubric",
        return_value=always_passes,
    ):
        call_command("assistant_eval_calibrate_judge", stdout=out)

    printed = out.getvalue()
    assert "Agreement: 13/31" in printed
    assert printed.count("expected False, judged True") == 18
