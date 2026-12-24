from typing import Any

from django.core.management.base import BaseCommand

from baserow_enterprise.assistant.evals.judge import get_judge_model
from baserow_enterprise.assistant.evals.rubric_calibration import calibrate


class Command(BaseCommand):
    help = (
        "Run the rubric judge on hand-labelled conversations and report how often "
        "it agrees with the labels. Set BASEROW_EVAL_JUDGE_MODEL to try a model."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        results = calibrate()
        disagreements = [
            (item, verdict)
            for item, verdict in results
            if verdict.passed != item.expected
        ]
        self.stdout.write(
            f"Agreement: {len(results) - len(disagreements)}/{len(results)} "
            f"({get_judge_model()})"
        )
        for item, verdict in disagreements:
            self.stdout.write(
                f"  expected {item.expected}, judged {verdict.passed}: {item.rubric}\n"
                f"    answer: {item.conversation[-1]['content']}\n"
                f"    judge: {verdict.explanation}"
            )
