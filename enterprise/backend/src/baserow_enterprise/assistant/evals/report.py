"""Read eval experiments as measurements: pass rates with intervals, flaky cases
and token use, and whether two experiments differ by more than run-to-run noise."""

from __future__ import annotations

import random
import statistics
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from baserow_enterprise.assistant.evals.registry import cases_by_dataset

RESAMPLES = 2000
CASE_CHANGE_THRESHOLD = 0.5
JUDGE_SCORES = ("answer_quality",)


@dataclass(frozen=True)
class RunRecord:
    case_id: str
    passed: bool
    input_tokens: int | None = None
    request_count: int | None = None
    cache_read_tokens: int | None = None
    scores: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Summary:
    cases: int
    runs: int
    pass_rate: float
    interval: tuple[float, float]
    flaky_cases: tuple[str, ...]
    median_input_tokens: int | None
    median_requests: float | None
    cached_share: float | None
    mean_scores: dict[str, float]


@dataclass(frozen=True)
class Comparison:
    cases: int
    difference: float
    interval: tuple[float, float]
    regressed: tuple[str, ...]
    improved: tuple[str, ...]

    @property
    def beyond_noise(self) -> bool:
        low, high = self.interval
        return self.cases > 1 and (low > 0 or high < 0)


def case_pass_rates(records: Iterable[RunRecord]) -> dict[str, float]:
    """
    :param records: The runs of one experiment.
    :return: For each case, the share of its runs that passed.
    """

    outcomes: dict[str, list[bool]] = defaultdict(list)
    for record in records:
        outcomes[record.case_id].append(record.passed)
    return {case_id: sum(passes) / len(passes) for case_id, passes in outcomes.items()}


def _interval(values: list[float]) -> tuple[float, float]:
    """
    A 95% interval for the mean of per-case values. Cases are resampled, not runs,
    because the runs of one case are not independent measurements.

    :param values: One value per case.
    :return: The lower and upper bound, equal to the mean for fewer than two cases.
    """

    if len(values) < 2:
        mean = statistics.fmean(values) if values else 0.0
        return mean, mean
    rng = random.Random(0)
    means = sorted(
        statistics.fmean(rng.choices(values, k=len(values))) for _ in range(RESAMPLES)
    )
    return means[int(RESAMPLES * 0.025)], means[int(RESAMPLES * 0.975) - 1]


def _median(values: list[int]) -> float | None:
    return statistics.median(values) if values else None


def summarize(records: list[RunRecord]) -> Summary:
    """
    :param records: The runs of one experiment, any number per case.
    :return: The mean per-case pass rate with its interval, the cases whose runs
        disagree, the median input tokens and requests of a run, the share of all
        input tokens that was read from the prompt cache, and the mean of each
        judge score over the runs that have it.
    """

    rates = case_pass_rates(records)
    values = list(rates.values())
    tokens = _median([r.input_tokens for r in records if r.input_tokens is not None])
    total_input = sum(r.input_tokens or 0 for r in records)
    return Summary(
        cases=len(rates),
        runs=len(records),
        pass_rate=statistics.fmean(values) if values else 0.0,
        interval=_interval(values),
        flaky_cases=tuple(sorted(c for c, rate in rates.items() if 0 < rate < 1)),
        median_input_tokens=None if tokens is None else int(tokens),
        median_requests=_median(
            [r.request_count for r in records if r.request_count is not None]
        ),
        cached_share=(
            sum(r.cache_read_tokens or 0 for r in records) / total_input
            if total_input
            else None
        ),
        mean_scores={
            name: statistics.fmean(values)
            for name in JUDGE_SCORES
            if (values := [r.scores[name] for r in records if name in r.scores])
        },
    )


def compare(baseline: list[RunRecord], candidate: list[RunRecord]) -> Comparison:
    """
    Compare two experiments case by case, over the cases both ran.

    :param baseline: The runs of the reference experiment.
    :param candidate: The runs of the experiment under test.
    :return: The mean change in per-case pass rate with its interval, and the cases
        whose pass rate moved by at least ``CASE_CHANGE_THRESHOLD``.
    """

    before = case_pass_rates(baseline)
    after = case_pass_rates(candidate)
    changes = {c: after[c] - before[c] for c in before.keys() & after.keys()}
    values = list(changes.values())
    return Comparison(
        cases=len(changes),
        difference=statistics.fmean(values) if values else 0.0,
        interval=_interval(values),
        regressed=tuple(
            sorted(c for c, d in changes.items() if d <= -CASE_CHANGE_THRESHOLD)
        ),
        improved=tuple(
            sorted(c for c, d in changes.items() if d >= CASE_CHANGE_THRESHOLD)
        ),
    )


def _judge_scores(evaluations: Iterable[Any]) -> dict[str, dict[str, float]]:
    """
    :param evaluations: The evaluation runs of a Phoenix experiment.
    :return: The judge scores of each experiment run, by run ID and score name.
    """

    scores: dict[str, dict[str, float]] = defaultdict(dict)
    for evaluation in evaluations:
        score = (evaluation.result or {}).get("score")
        if evaluation.name in JUDGE_SCORES and score is not None:
            scores[evaluation.experiment_run_id][evaluation.name] = score
    return scores


def _record(
    case_id: str, run: dict[str, Any], scores: dict[str, float]
) -> RunRecord | None:
    """
    :param case_id: The case the run belongs to.
    :param run: A Phoenix experiment run.
    :param scores: The judge scores of the run.
    :return: The run as a record, or None for a skipped run. An errored run counts
        as failed.
    """

    output = run.get("output") or {}
    if "skipped" in output:
        return None
    usage = output.get("usage") or {}
    return RunRecord(
        case_id=case_id,
        passed=run.get("error") is None and output.get("passed") is True,
        input_tokens=usage.get("input_tokens"),
        request_count=output.get("request_count"),
        cache_read_tokens=usage.get("cache_read_tokens"),
        scores=scores,
    )


def fetch_records(client: Any, experiment_name: str) -> dict[str, list[RunRecord]]:
    """
    Read the newest experiment with a name from every code dataset. The registry
    must be loaded first.

    :param client: The Phoenix client.
    :param experiment_name: The experiment name, shared across datasets by a run.
    :return: The run records per dataset, without the datasets that have no
        experiment of that name.
    """

    records: dict[str, list[RunRecord]] = {}
    for dataset_name in cases_by_dataset():
        dataset = client.datasets.get_dataset(dataset=dataset_name)
        experiments = [
            experiment
            for experiment in client.experiments.list(dataset_id=dataset.id)
            if experiment.get("name") == experiment_name
        ]
        if not experiments:
            continue
        case_ids = {
            key: example["metadata"]["case_id"]
            for example in dataset.examples
            if example.get("metadata", {}).get("case_id")
            for key in (example.get("node_id"), example["id"])
            if key
        }
        experiment = client.experiments.get_experiment(
            experiment_id=experiments[0]["id"]
        )
        scores = _judge_scores(experiment.get("evaluation_runs", []))
        records[dataset_name] = [
            record
            for run in experiment["task_runs"]
            if (case_id := case_ids.get(run["dataset_example_id"]))
            and (record := _record(case_id, run, scores.get(run.get("id"), {})))
            is not None
        ]
    return records
