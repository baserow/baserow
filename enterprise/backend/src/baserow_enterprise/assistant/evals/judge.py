"""LLM-as-judge evaluators.

``docs_answer_judge`` grades an assistant answer to a Baserow end-user
documentation question against the sources it cited and the topic keywords a
good answer should touch.

``rubric_judge`` decides whether the answers of a case satisfy its rubric, given
the tool calls and results that show what really happened.
"""

from __future__ import annotations

import json
import os
from typing import Any

from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

DEFAULT_JUDGE_MODEL = "groq:openai/gpt-oss-120b"
# Without it, one stalled judge request blocks an eval run for good.
JUDGE_SETTINGS: ModelSettings = {"timeout": 60}

JUDGE_INSTRUCTIONS = """\
You are grading an AI assistant's answer to a Baserow end-user documentation
question. You are given the question, the assistant's answer, the
documentation sources it cited, topic keywords a good answer should touch,
and — when available — a reference answer.

Score from 0.0 to 1.0 for factual correctness, helpfulness, and groundedness
in the cited sources. Penalize confident claims that are not supported by
the sources.

When a reference answer is given, weigh factual agreement with it heavily:
it is the ideal answer, not the only acceptable phrasing, so score down only
for real factual or completeness gaps against it, not wording differences.

Write a 1-3 sentence explanation naming what's wrong or missing, or why the
answer is good.
"""


class JudgeVerdict(PydanticBaseModel):
    score: float = Field(ge=0.0, le=1.0, description="Overall answer quality score.")
    explanation: str = Field(
        description="1-3 sentences on what's wrong, missing, or good."
    )


docs_answer_judge: Agent[None, JudgeVerdict] = Agent(
    output_type=JudgeVerdict,
    instructions=JUDGE_INSTRUCTIONS,
    name="docs_answer_judge",
)


def get_judge_model() -> str:
    """Return the pydantic-ai model string to use for judge agents."""

    return os.environ.get("BASEROW_EVAL_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL


def judge_docs_answer(
    question: str,
    answer: str,
    sources: list[str],
    keywords: list[str],
    reference_answer: str | None = None,
) -> JudgeVerdict:
    """Score a kuma-docs answer for correctness, helpfulness, and groundedness.

    Raises whatever the underlying agent run raises; handling a judge
    failure is the caller's problem.
    """

    prompt = (
        f"Question: {question}\n\n"
        f"Answer: {answer}\n\n"
        f"Cited sources: {sources}\n\n"
        f"Topic keywords a good answer should touch: {keywords}"
    )
    if reference_answer:
        prompt += f"\n\nReference answer (ideal, not the only correct phrasing):\n{reference_answer}"
    result = docs_answer_judge.run_sync(
        prompt, model=get_judge_model(), model_settings=JUDGE_SETTINGS
    )
    return result.output


RUBRIC_INSTRUCTIONS = """\
You check an AI assistant's answers against a rubric. You are given a
conversation: the user's messages, the tool calls the assistant made with their
results, and the assistant's answers. The tool results are the ground truth for
what happened; the assistant's own words are what you are checking.

Decide whether every statement of the rubric holds for the assistant's answers.
Judge only what the rubric asks: ignore tone, length and formatting unless the
rubric mentions them. An answer in another language than the rubric is judged by
its meaning.

`passed` is true only when the whole rubric holds. Explain in one or two
sentences, quoting the words that decided it.
"""

# Tool arguments and results can hold whole tables; answers are kept longer.
MAX_TOOL_CHARS = 1500
MAX_TEXT_CHARS = 4000


class RubricVerdict(PydanticBaseModel):
    passed: bool = Field(description="Whether every statement of the rubric holds.")
    explanation: str = Field(description="1-2 sentences naming what decided it.")


rubric_judge: Agent[None, RubricVerdict] = Agent(
    output_type=RubricVerdict,
    instructions=RUBRIC_INSTRUCTIONS,
    # One retry is not enough for the open models to return a valid verdict.
    retries=3,
    name="rubric_judge",
)


def _cut(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else f"{text[:limit]}…"


def format_conversation(messages: list[dict]) -> str:
    """
    :param messages: The messages of a run, as ``EvalRunOutput.messages`` holds them.
    :return: The conversation a judge reads: user messages, tool calls with their
        results and the assistant's text, one per line, without its reasoning.
    """

    lines = []
    for entry in messages:
        kind = entry["type"]
        if kind == "UserPromptPart":
            lines.append(f"User: {_cut(entry.get('content'), MAX_TEXT_CHARS)}")
        elif kind == "TextPart":
            lines.append(f"Assistant: {_cut(entry.get('content'), MAX_TEXT_CHARS)}")
        elif kind == "ToolCallPart":
            arguments = _cut(entry.get("args"), MAX_TOOL_CHARS)
            lines.append(f"Tool call ({entry['tool_name']}): {arguments}")
        elif entry["role"] == "user" and entry.get("tool_name"):
            result = _cut(entry.get("content"), MAX_TOOL_CHARS)
            lines.append(f"Tool result ({entry['tool_name']}): {result}")
    return "\n".join(lines)


def judge_rubric(messages: list[dict], rubric: str) -> RubricVerdict:
    """
    Decide whether the assistant's answers in a conversation satisfy a rubric.

    Raises whatever the underlying agent run raises; handling a judge failure is
    the caller's problem.

    :param messages: The messages of a run, as ``EvalRunOutput.messages`` holds them.
    :param rubric: What must be true of the assistant's answers.
    :return: The verdict and what decided it.
    """

    prompt = f"Rubric: {rubric}\n\nConversation:\n{format_conversation(messages)}"
    return rubric_judge.run_sync(
        prompt, model=get_judge_model(), model_settings=JUDGE_SETTINGS
    ).output
