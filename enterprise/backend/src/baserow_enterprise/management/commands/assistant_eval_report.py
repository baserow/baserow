from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from baserow_enterprise.assistant.evals.phoenix import get_phoenix_client
from baserow_enterprise.assistant.evals.registry import load_all
from baserow_enterprise.assistant.evals.report import (
    RunRecord,
    compare,
    fetch_records,
    summarize,
)


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


class Command(BaseCommand):
    help = (
        "Summarize an eval experiment from Phoenix: pass rate with a 95% interval, "
        "flaky cases and token use. With --compare, tell whether another experiment "
        "differs from it by more than run-to-run noise."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--experiment", required=True, help="Experiment name.")
        parser.add_argument(
            "--compare",
            default=None,
            help="Name of the experiment to compare against --experiment.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        load_all()
        client = get_phoenix_client()
        baseline = self._fetch(client, options["experiment"])
        self._write_summary(options["experiment"], baseline)
        if options["compare"]:
            candidate = self._fetch(client, options["compare"])
            self._write_summary(options["compare"], candidate)
            self._write_comparison(baseline, candidate)

    def _fetch(self, client: Any, name: str) -> dict[str, list[RunRecord]]:
        records = fetch_records(client, name)
        if not records:
            raise CommandError(f"No experiment named '{name}' was found in Phoenix.")
        return records

    def _write_summary(self, name: str, records: dict[str, list[RunRecord]]) -> None:
        self.stdout.write(f"\n{name}")
        everything = [record for runs in records.values() for record in runs]
        for label, runs in [*records.items(), ("all", everything)]:
            summary = summarize(runs)
            low, high = summary.interval
            self.stdout.write(
                f"  {label}: {_percent(summary.pass_rate)} passed "
                f"[{_percent(low)}, {_percent(high)}], "
                f"{summary.cases} cases, {summary.runs} runs, "
                f"median {summary.median_input_tokens} input tokens "
                f"and {summary.median_requests} requests, "
                f"{_percent(summary.cached_share)} of input read from cache"
                + "".join(
                    f", {name} {value:.2f}"
                    for name, value in summary.mean_scores.items()
                )
            )
            for case_id in summary.flaky_cases if label != "all" else ():
                self.stdout.write(f"    flaky: {case_id}")

    def _write_comparison(
        self,
        baseline: dict[str, list[RunRecord]],
        candidate: dict[str, list[RunRecord]],
    ) -> None:
        comparison = compare(
            [record for runs in baseline.values() for record in runs],
            [record for runs in candidate.values() for record in runs],
        )
        low, high = comparison.interval
        verdict = "beyond noise" if comparison.beyond_noise else "within noise"
        self.stdout.write(
            f"\nChange over {comparison.cases} shared cases: "
            f"{comparison.difference * 100:+.1f} points "
            f"[{low * 100:+.1f}, {high * 100:+.1f}], {verdict}"
        )
        for case_id in comparison.regressed:
            self.stdout.write(f"  regressed: {case_id}")
        for case_id in comparison.improved:
            self.stdout.write(f"  improved: {case_id}")
