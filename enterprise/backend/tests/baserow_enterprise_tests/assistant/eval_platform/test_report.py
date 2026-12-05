from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command

import pytest

from baserow_enterprise.assistant.evals import registry
from baserow_enterprise.assistant.evals.report import (
    RunRecord,
    compare,
    fetch_records,
    summarize,
)
from baserow_enterprise.assistant.evals.types import EvalCase


def _runs(case_id: str, *outcomes: bool, tokens: int = 1000) -> list[RunRecord]:
    return [
        RunRecord(
            case_id,
            passed,
            input_tokens=tokens,
            request_count=4,
            cache_read_tokens=tokens // 2,
        )
        for passed in outcomes
    ]


def test_summary_averages_cases_and_names_the_flaky_ones():
    records = [
        *_runs("a", True, True, True),
        *_runs("b", True, False, True, tokens=3000),
        *_runs("c", False, False, False),
    ]

    summary = summarize(records)

    assert summary.cases == 3
    assert summary.runs == 9
    assert summary.pass_rate == pytest.approx((1 + 2 / 3 + 0) / 3)
    assert summary.flaky_cases == ("b",)
    assert summary.median_input_tokens == 1000
    assert summary.median_requests == 4
    assert summary.cached_share == 0.5
    low, high = summary.interval
    assert low < summary.pass_rate < high


def test_identical_experiments_differ_within_noise():
    records = [*_runs("a", True, False), *_runs("b", True, True)]

    comparison = compare(records, records)

    assert comparison.difference == 0
    assert not comparison.beyond_noise
    assert comparison.regressed == comparison.improved == ()


def test_a_shift_on_every_case_is_beyond_noise():
    cases = [f"case-{index}" for index in range(12)]
    baseline = [run for case in cases for run in _runs(case, False, False, True)]
    candidate = [run for case in cases for run in _runs(case, True, True, True)]
    candidate += _runs("only-in-candidate", False)

    comparison = compare(baseline, candidate)

    assert comparison.cases == 12, "only the cases both experiments ran"
    assert comparison.difference == pytest.approx(2 / 3)
    assert comparison.beyond_noise
    assert comparison.improved == tuple(sorted(cases))


class _FakeClient:
    def __init__(
        self,
        runs_by_experiment: dict[str, list[dict]],
        evaluations_by_experiment: dict[str, list[SimpleNamespace]] | None = None,
    ):
        self._runs = runs_by_experiment
        self._evaluations = evaluations_by_experiment or {}
        examples = [{"id": "ex-1", "node_id": "node-1", "metadata": {"case_id": "r/a"}}]
        self.datasets = SimpleNamespace(
            get_dataset=lambda dataset: SimpleNamespace(id="ds-1", examples=examples)
        )
        self.experiments = SimpleNamespace(
            list=lambda dataset_id: [
                {"id": "exp-new", "name": "candidate"},
                {"id": "exp-old", "name": "candidate"},
                {"id": "exp-base", "name": "baseline"},
            ],
            get_experiment=lambda experiment_id: {
                "task_runs": self._runs[experiment_id],
                "evaluation_runs": self._evaluations.get(experiment_id, []),
            },
        )


@pytest.fixture
def one_registered_case():
    case = EvalCase(
        id="r/a",
        dataset="report-test",
        prompt="do it",
        scenario="empty-workspace",
        checks=lambda *args: [],
    )
    with (
        patch.object(registry, "_cases", {case.id: case}),
        patch.object(registry, "_loaded", True),
    ):
        yield


def _run(passed: bool, **extra) -> dict:
    usage = {"input_tokens": 500, "cache_read_tokens": 400}
    output = {"passed": passed, "request_count": 3, "usage": usage}
    return {"dataset_example_id": "node-1", "output": output, "error": None, **extra}


def test_fetch_reads_the_newest_experiment_with_the_name(one_registered_case):
    client = _FakeClient(
        {
            "exp-new": [
                _run(True),
                _run(True, error="crashed"),
                {"dataset_example_id": "node-1", "output": {"skipped": "stopped"}},
                _run(True, dataset_example_id="added-in-the-ui"),
            ],
        }
    )

    records = fetch_records(client, "candidate")

    assert records == {
        "report-test": [
            RunRecord("r/a", True, 500, 3, 400),
            RunRecord("r/a", False, 500, 3, 400),
        ]
    }
    assert fetch_records(client, "missing") == {}


def _evaluation(run_id: str, name: str, score: float | None) -> SimpleNamespace:
    return SimpleNamespace(
        experiment_run_id=run_id, name=name, result={"score": score, "label": None}
    )


def test_fetch_reads_the_scores_the_judges_gave_each_run(one_registered_case):
    client = _FakeClient(
        {"exp-new": [_run(True, id="run-1"), _run(True, id="run-2")]},
        {
            "exp-new": [
                _evaluation("run-1", "answer_quality", 0.75),
                _evaluation("run-1", "passed", 1.0),
                _evaluation("run-2", "answer_quality", None),
            ]
        },
    )

    records = fetch_records(client, "candidate")["report-test"]

    assert [record.scores for record in records] == [{"answer_quality": 0.75}, {}]


def test_summary_averages_each_judge_score_over_the_runs_that_have_it():
    records = [
        RunRecord("docs/a", True, scores={"answer_quality": 0.8}),
        RunRecord("docs/a", True, scores={"answer_quality": 0.6}),
        RunRecord("docs/b", True),
    ]

    assert summarize(records).mean_scores == pytest.approx({"answer_quality": 0.7})


def test_command_prints_both_summaries_and_the_verdict(one_registered_case):
    client = _FakeClient(
        {
            "exp-base": [_run(False), _run(True)],
            "exp-new": [_run(True, id="run-1"), _run(True)],
        },
        {"exp-new": [_evaluation("run-1", "answer_quality", 0.75)]},
    )
    out = StringIO()

    with patch(
        "baserow_enterprise.management.commands.assistant_eval_report."
        "get_phoenix_client",
        return_value=client,
    ):
        call_command(
            "assistant_eval_report",
            "--experiment",
            "baseline",
            "--compare",
            "candidate",
            stdout=out,
        )

    printed = out.getvalue()
    assert "report-test: 50.0% passed" in printed
    assert "80.0% of input read from cache" in printed
    assert "flaky: r/a" in printed
    assert "report-test: 100.0% passed" in printed
    assert "answer_quality 0.75" in printed
    assert "+50.0 points" in printed
    assert "improved: r/a" in printed
