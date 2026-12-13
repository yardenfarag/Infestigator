"""Which language model plays which role. THE one place to change a model.

Model names are OpenRouter identifiers. The choice was made from measurements; the table is in
``docs/decisions.md``. Run ``uv run python scripts/eval_agents.py`` to compare candidates on our
own checks before changing a line here.
"""

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class ModelChoice:
    """A model and how it is called for one role.

    Attributes:
        model: OpenRouter model identifier.
        max_tokens: Longest reply the model may produce. Also a cost cap per call.
        temperature: 0 is the most predictable; higher gives more varied wording.
        reasoning_effort: How much the model may think before it answers (``none``, ``low``,
            ...). Thinking is paid for as output and counts against ``max_tokens``. ``None``
            leaves it to the model's own default.
    """

    model: str
    max_tokens: int
    temperature: float
    reasoning_effort: str | None = None


PATIENT: Final = ModelChoice(
    model="deepseek/deepseek-v4.1-flash", max_tokens=160, temperature=0.8, reasoning_effort="none"
)
"""Puts case facts into the patient's own words. Varied wording is wanted here."""

GAME_MASTER: Final = ModelChoice(
    model="deepseek/deepseek-v4.1-flash", max_tokens=200, temperature=0.0, reasoning_effort="none"
)
"""Decides what a typed question is about. Predictable routing is wanted here."""

EVAL_CANDIDATES: Final[dict[str, str]] = {
    "anthropic/claude-haiku-5.5": "none",
    "openai/gpt-6-luna": "none",
    "google/gemini-3.5-flash-lite": "minimal",
    "deepseek/deepseek-v4.1-flash": "none",
    "qwen/qwen3.8-flash": "none",
    "mistralai/mistral-small-2603": "none",
    "meta/muse-ember": "minimal",
    "z-ai/glm-5.3-flash": "minimal",
}
"""Models the evaluation script compares, each with the least thinking it accepts.

One small, current model from each of eight vendors, chosen on 2026-12-13 from OpenRouter's
public list with one rule: supports tool calling and JSON output, text only, at most $0.50 per
million input tokens, released in the last year. 96 models fit; these are one per vendor.

The value is the ``reasoning_effort`` the model is called with. Three of them answer 400
"Reasoning is mandatory" to ``none`` (measured the same day), so they get ``minimal``.
"""
