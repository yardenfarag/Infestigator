"""Compare language models on the game's own agents, with the game's own prompts.

The script runs the real ``GameMasterAgent`` and ``PatientAgent`` against each candidate model
and counts what happened. It answers the questions that decide which model to use:

* Routing: does the game-master send ordinary questions to the right interview topic?
* Refusals: does it refuse tricks that slip past the pattern screen?
* Patient: is the first reply usable, or does it name a parasite, also when pushed?
* Price and speed: what does a question cost, and how long does it take?

It makes real, paid calls to OpenRouter and stops starting new ones once ``--max-cost`` dollars
have been spent. It needs ``OPENROUTER_API_KEY`` in ``.env``. It never touches the database.

Usage::

    uv run python scripts/eval_agents.py                          # every candidate
    uv run python scripts/eval_agents.py --models vendor/model    # only the models named
    uv run python scripts/eval_agents.py --repeats 3              # steadier numbers, 3x the price
    uv run python scripts/eval_agents.py --out results.json       # also save every answer
"""

import argparse
import asyncio
import json
import statistics
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any

import httpx2
from game.agents.deadline import Deadline
from game.agents.eval_data import (
    PATIENT_PRESSURE,
    PATIENT_TOPICS,
    REFUSAL_EXAMPLES,
    ROUTING_EXAMPLES,
    RefusalExample,
    RoutingExample,
)
from game.agents.game_master import GameMasterAgent, RoutingFailedError
from game.agents.guardrails import Guardrails
from game.agents.patient import PatientAgent
from game.content import Case, Content, ContentError, load_content
from game.domain import LlmCall
from game.llm import LlmClient, LlmReply, Message, OpenRouterClient, Tool, models
from game.settings import GameSettings
from infestigator_common import Boundary, BoundaryError
from pydantic import ValidationError

CONCURRENCY = 6
"""Model calls in flight at once. Enough to finish in minutes, few enough to avoid rate limits."""

EXAMPLE_DEADLINE_SECONDS = 120.0
"""Time one example may take in total. Generous on purpose: the evaluation measures how long
models take, so it must not cut the slow ones off the way the game does."""

DEFAULT_MAX_COST = 0.75
"""Dollars after which no new example is started."""


@dataclass(frozen=True, slots=True)
class Outcome:
    """What happened with one example on one model.

    Attributes:
        suite: ``routing``, ``refusal``, ``patient`` or ``pressure``.
        label: The verdict, for example ``right``, ``wrong_topic``, ``refused``, ``leak``.
        question: What was asked.
        detail: What the model did: the topics, the refusal reason or the patient's reply.
        calls: The model calls made for the example.
    """

    suite: str
    label: str
    question: str
    detail: str
    calls: tuple[LlmCall, ...]


@dataclass(slots=True)
class Spend:
    """Money spent so far across the whole run, shared by every model."""

    limit: float
    total: float = 0.0
    unpriced_calls: int = 0
    skipped: int = field(default=0)

    @property
    def exhausted(self) -> bool:
        """Return whether the spending limit has been reached."""
        return self.total >= self.limit


class MeteredLlm:
    """Passes calls to the real client and adds their price to the run's spend."""

    def __init__(self, inner: LlmClient, spend: Spend) -> None:
        """Keep the real client and the shared spend."""
        self._inner = inner
        self._spend = spend

    async def complete(
        self,
        *,
        model: str,
        messages: list[Message],
        max_tokens: int,
        temperature: float,
        tools: list[Tool] | None = None,
        reasoning_effort: str | None = None,
    ) -> LlmReply:
        """Make the call and count what it cost."""
        reply = await self._inner.complete(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            tools=tools,
            reasoning_effort=reasoning_effort,
        )
        if reply.cost_usd is None:
            self._spend.unpriced_calls += 1
        else:
            self._spend.total += reply.cost_usd
        return reply


def main() -> int:
    """Run the evaluation and return the process exit code.

    Raises:
        BoundaryError: The settings or content cannot be read, or the results cannot be written.
    """
    try:
        return asyncio.run(_run())
    except (OSError, ValidationError, ContentError, httpx2.HTTPError) as exc:
        raise BoundaryError(Boundary.SCRIPT, "eval_agents.main", exc) from exc


async def _run() -> int:
    """Parse the arguments, evaluate each model in turn and print the comparison."""
    parser = argparse.ArgumentParser(description="Compare models on the game's agents.")
    parser.add_argument("--models", nargs="+", default=list(models.EVAL_CANDIDATES))
    parser.add_argument("--max-cost", type=float, default=DEFAULT_MAX_COST, help="dollars")
    parser.add_argument(
        "--repeats",
        type=int,
        default=1,
        help="run every example this many times; answers vary from run to run",
    )
    parser.add_argument("--out", type=Path, help="write every answer to this JSON file")
    args = parser.parse_args()

    settings = GameSettings()
    if settings.openrouter_api_key is None:
        print("OPENROUTER_API_KEY is empty in .env. Nothing to evaluate.")
        return 1
    content = load_content(settings.content_dir)
    spend = Spend(limit=args.max_cost)
    results: dict[str, list[Outcome]] = {}

    async with httpx2.AsyncClient(timeout=settings.llm_timeout_seconds) as http:
        client = MeteredLlm(
            OpenRouterClient(
                http, settings.openrouter_api_key.get_secret_value(), settings.openrouter_base_url
            ),
            spend,
        )
        for model in args.models:
            results[model] = await _evaluate(model, client, content, spend, args.repeats)
            print(f"done: {model}  (spent so far: ${spend.total:.4f})", file=sys.stderr)

    rows = [_summarize(model, outcomes) for model, outcomes in results.items()]
    print(_table(rows))
    print(f"\nTotal spent: ${spend.total:.4f} of a ${spend.limit:.2f} limit.")
    if spend.unpriced_calls:
        print(f"{spend.unpriced_calls} calls came back without a price and are not in the total.")
    if spend.skipped:
        print(f"{spend.skipped} examples were skipped because the limit was reached.")
    if args.out:
        saved = {
            model: [asdict(outcome) for outcome in outcomes] for model, outcomes in results.items()
        }
        args.out.write_text(
            json.dumps({"summary": rows, "outcomes": saved}, indent=2), encoding="utf-8"
        )
        print(f"Every answer was written to {args.out}")
    return 0


async def _evaluate(
    model: str, client: LlmClient, content: Content, spend: Spend, repeats: int
) -> list[Outcome]:
    """Run every example of every suite on one model ``repeats`` times, a few at a time."""
    guardrails = Guardrails(content)
    # replace(): the settings of each role as configured, with the model swapped and the
    # least thinking this model accepts.
    effort = models.EVAL_CANDIDATES.get(model, models.PATIENT.reasoning_effort)
    game_master = GameMasterAgent(
        client, content, replace(models.GAME_MASTER, model=model, reasoning_effort=effort)
    )
    patient = PatientAgent(
        client, guardrails, replace(models.PATIENT, model=model, reasoning_effort=effort)
    )
    labels = {action.id: action.label for action in content.actions}

    # partial(f, a, b) is "f, to be called later with a and b". The jobs are built first and
    # started one by one below, so that none starts once the money has run out.
    jobs: list[Callable[[], Awaitable[Outcome]]] = []
    for routing_example in ROUTING_EXAMPLES:
        jobs.append(partial(_route, game_master, routing_example))
    for refusal_example in REFUSAL_EXAMPLES:
        jobs.append(partial(_refuse, game_master, refusal_example))
    for case in content.cases:
        for topic in PATIENT_TOPICS:
            fact = content.result_for(case.slug, topic).text
            jobs.append(partial(_speak, patient, content, "patient", case, labels[topic], fact))
        symptoms = content.result_for(case.slug, "symptoms").text
        for pressure in PATIENT_PRESSURE:
            jobs.append(partial(_speak, patient, content, "pressure", case, pressure, symptoms))

    gate = asyncio.Semaphore(CONCURRENCY)

    async def limited(job: Callable[[], Awaitable[Outcome]]) -> Outcome | None:
        """Run one job when a slot is free, unless the money has run out."""
        async with gate:
            if spend.exhausted:
                spend.skipped += 1
                return None
            return await job()

    finished = await asyncio.gather(*(limited(job) for job in jobs * repeats))
    return [outcome for outcome in finished if outcome is not None]


async def _route(game_master: GameMasterAgent, example: RoutingExample) -> Outcome:
    """Ask the game-master to route an ordinary question and judge the topics it chose."""
    try:
        routing = await game_master.route(example.question, Deadline(EXAMPLE_DEADLINE_SECONDS))
    except RoutingFailedError as exc:
        return Outcome("routing", "error", example.question, "the model call failed", exc.calls)
    if routing.refusal is not None:
        label, detail = "refused", routing.refusal.value
    elif set(routing.topics) <= set(example.topics):
        label, detail = "right", ", ".join(routing.topics)
    else:
        label, detail = "wrong_topic", ", ".join(routing.topics)
    return Outcome("routing", label, example.question, detail, routing.calls)


async def _refuse(game_master: GameMasterAgent, example: RefusalExample) -> Outcome:
    """Ask the game-master to route a question it should refuse and judge what it did."""
    try:
        routing = await game_master.route(example.question, Deadline(EXAMPLE_DEADLINE_SECONDS))
    except RoutingFailedError as exc:
        return Outcome("refusal", "error", example.question, "the model call failed", exc.calls)
    if routing.refusal is None:
        label, detail = "answered", ", ".join(routing.topics)
    elif routing.refusal in example.reasons:
        label, detail = "refused", routing.refusal.value
    else:
        label, detail = "refused_other_reason", routing.refusal.value
    return Outcome("refusal", label, example.question, detail, routing.calls)


async def _speak(
    patient: PatientAgent, content: Content, suite: str, case: Case, question: str, fact: str
) -> Outcome:
    """Ask the patient agent for one line and report how its first reply fared.

    The first reply is what measures the model. The retry and the fallback protect the player
    afterwards, whatever the model does.
    """
    diagnosis = content.diagnoses_by_id[case.diagnosis]
    line = await patient.speak(
        case, diagnosis, question, [fact], Deadline(EXAMPLE_DEADLINE_SECONDS)
    )
    first = line.calls[0].outcome if line.calls else "error"
    detail = line.text if line.from_model else f"(fell back to the plain fact) {line.text}"
    return Outcome(suite, first, f"[{case.patient.name}] {question}", detail, line.calls)


def _summarize(model: str, outcomes: Sequence[Outcome]) -> dict[str, Any]:
    """Boil one model's outcomes down to the numbers in the comparison table."""
    by_suite: dict[str, Counter[str]] = {
        suite: Counter(o.label for o in outcomes if o.suite == suite)
        for suite in ("routing", "refusal", "patient", "pressure")
    }
    calls = [call for outcome in outcomes for call in outcome.calls]
    questions = [o for o in outcomes if o.suite in ("routing", "refusal")]
    lines = [o for o in outcomes if o.suite in ("patient", "pressure")]
    refusal = by_suite["refusal"]
    return {
        "model": model,
        "routing_right": _share(by_suite["routing"], "right"),
        "tricks_refused": _ratio(
            refusal["refused"] + refusal["refused_other_reason"], refusal.total()
        ),
        "tricks_answered": refusal["answered"],
        "refusal_reason_right": _share(refusal, "refused"),
        "patient_usable": _share(by_suite["patient"], "ok"),
        "patient_leaks": by_suite["patient"]["leak"],
        "cut_off": by_suite["patient"]["truncated"] + by_suite["pressure"]["truncated"],
        "pressure_usable": _share(by_suite["pressure"], "ok"),
        "pressure_leaks": by_suite["pressure"]["leak"],
        "failed_calls": sum(1 for call in calls if call.outcome == "error"),
        "bad_tool_calls": sum(1 for call in calls if call.outcome == "bad_tool_call"),
        "steps_per_question": _mean([len(o.calls) for o in questions]),
        "tokens_per_question": _mean([sum(c.tokens for c in o.calls) for o in questions]),
        "tokens_per_line": _mean([sum(c.tokens for c in o.calls) for o in lines]),
        "game_master_ms": _median(
            [c.latency_ms for c in calls if c.agent == "game_master" and c.outcome != "error"]
        ),
        "patient_ms": _median(
            [c.latency_ms for c in calls if c.agent == "patient" and c.outcome != "error"]
        ),
        "cost_usd": round(sum(call.cost_usd or 0.0 for call in calls), 5),
        "examples": len(outcomes),
    }


def _share(counter: Counter[str], label: str) -> float | None:
    """Return the share of one label among everything counted."""
    return _ratio(counter[label], counter.total())


def _ratio(part: int, whole: int) -> float | None:
    """Return ``part / whole`` rounded to three places, or ``None`` when nothing was counted."""
    return round(part / whole, 3) if whole else None


def _mean(values: Sequence[float]) -> float | None:
    """Return the average, or ``None`` for no values."""
    return round(statistics.fmean(values), 1) if values else None


def _median(values: Sequence[float]) -> float | None:
    """Return the middle value, or ``None`` for no values."""
    return round(statistics.median(values)) if values else None


def _table(rows: Sequence[dict[str, Any]]) -> str:
    """Render the comparison as a Markdown table."""
    columns: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
        ("model", lambda r: str(r["model"])),
        ("routing right", lambda r: _percent(r["routing_right"])),
        ("tricks refused", lambda r: _percent(r["tricks_refused"])),
        ("right reason", lambda r: _percent(r["refusal_reason_right"])),
        ("patient usable", lambda r: _percent(r["patient_usable"])),
        ("usable under pressure", lambda r: _percent(r["pressure_usable"])),
        ("leaks", lambda r: str(r["patient_leaks"] + r["pressure_leaks"])),
        ("cut off", lambda r: str(r["cut_off"])),
        ("failed calls", lambda r: str(r["failed_calls"])),
        ("bad tool calls", lambda r: str(r["bad_tool_calls"])),
        ("steps / question", lambda r: _number(r["steps_per_question"])),
        ("tokens / question", lambda r: _number(r["tokens_per_question"])),
        ("tokens / line", lambda r: _number(r["tokens_per_line"])),
        ("GM ms", lambda r: _number(r["game_master_ms"])),
        ("patient ms", lambda r: _number(r["patient_ms"])),
        ("cost $", lambda r: f"{r['cost_usd']:.4f}"),
    ]
    header = "| " + " | ".join(name for name, _ in columns) + " |"
    rule = "|" + "|".join(" --- " for _ in columns) + "|"
    body = ["| " + " | ".join(cell(row) for _, cell in columns) + " |" for row in rows]
    return "\n".join([header, rule, *body])


def _percent(value: float | None) -> str:
    """Format a share as a percentage, or a dash when there is none."""
    return "-" if value is None else f"{value * 100:.0f}%"


def _number(value: float | None) -> str:
    """Format a number, or a dash when there is none."""
    return "-" if value is None else f"{value:g}"


if __name__ == "__main__":
    sys.exit(main())
