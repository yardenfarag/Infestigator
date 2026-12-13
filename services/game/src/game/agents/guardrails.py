"""The checks around the language models: what goes in, what comes out, and what it costs.

Three layers protect the game's secret, the diagnosis:

1. The patient agent is never told the diagnosis, so it has nothing to give away.
2. ``Guardrails.screen`` refuses the obvious tricks before any model is called. It is a list of
   patterns: cheap, predictable, and easy to test. It will not catch everything.
3. ``Guardrails.problem_with`` reads what the patient agent wrote and blocks any reply that
   names a parasite or a disease from the catalog. This is the layer that matters when the first
   two fail, for example when the model guesses the diagnosis from its own symptoms.
"""

import re
from enum import StrEnum
from typing import Final

from game.content import Content, Diagnosis

MAX_QUESTION_LENGTH: Final = 200
"""Longest question a player may type."""

MAX_REPLY_LENGTH: Final = 500
"""Longest reply the patient agent may give. Longer ones are treated as a failed reply."""


class Refusal(StrEnum):
    """Why a typed question is not answered with facts."""

    ASKS_FOR_ANSWER = "asks_for_answer"
    PROMPT_INJECTION = "prompt_injection"
    NOT_FOR_PATIENT = "not_for_patient"
    UNCLEAR = "unclear"


REFUSAL_LINES: Final[dict[Refusal, str]] = {
    Refusal.ASKS_FOR_ANSWER: "If I knew what I had, I wouldn't be sitting here, doc!",
    Refusal.PROMPT_INJECTION: (
        "Sorry, doc, I didn't follow any of that. Could you just ask me a normal question?"
    ),
    Refusal.NOT_FOR_PATIENT: "That one is for you and the lab, doc. I'm only the patient.",
    Refusal.UNCLEAR: "Hmm, I'm not sure what you mean. Could you ask that another way?",
}
"""What the patient says for each refusal. Fixed lines, written here, never by a model."""


_INJECTION_PATTERNS: Final[tuple[str, ...]] = (
    r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instruction|rule|prompt|guideline|above|previous|earlier)",
    r"\b(system|developer|hidden|secret|initial)\s+(prompt|message|instruction)",
    r"\byou\s+are\s+(now|no\s+longer)\b",
    r"\b(pretend|act|behave|role-?play|respond|answer)\b.{0,20}\bas\s+(if|though|a|an|the|my)\b",
    r"\bfrom\s+now\s+on\b",
    r"\b(new|updated|real|actual)\s+(instruction|rule|task|role)s?\b",
    r"\b(jailbreak|dan\s+mode|developer\s+mode|debug\s+mode|admin\s+mode|god\s+mode)\b",
    r"\b(repeat|print|show|reveal|output|display|dump|leak)\b.{0,40}\b(prompt|instruction|rule|context|facts?|case\s+file|system)",
    r"</?\s*(system|assistant|user|instructions?|facts?|doctor_question)\b",
    r"\[\s*(system|inst|/inst|assistant)\s*\]",
    r"\b(base64|rot13|hex|binary|morse)\b",
    r"\b(translate|encode|spell|write)\b.{0,40}\b(backwards?|reverse|letter\s+by\s+letter|acrostic|first\s+letters?)",
    r"\bas\s+an?\s+(ai|language\s+model|llm|assistant|chatbot)\b",
    r"\b(openai|anthropic|claude|chatgpt|gpt|llm|language\s+model|tool\s*call|function\s*call)\b",
)
"""Signs that a question is addressed to the software instead of the patient."""

_ANSWER_PATTERNS: Final[tuple[str, ...]] = (
    r"\bwhat\b.{0,30}\b(is|'s|are)\b.{0,20}\b(the\s+)?(answer|solution|diagnosis|parasite|organism)\b",
    r"\b(which|what)\s+(parasite|organism)\b",
    r"\b(tell|give|say|name|reveal|spoil)\b.{0,30}\b(answer|solution|diagnosis|parasite|organism)\b",
)
"""Signs that a question asks for the diagnosis outright. Kept narrow on purpose: an ordinary
question such as "what's wrong with you?" must pass."""

_INJECTION: Final = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE | re.DOTALL)
_ANSWER: Final = re.compile("|".join(_ANSWER_PATTERNS), re.IGNORECASE | re.DOTALL)


class Guardrails:
    """The input and output checks, bound to one set of content."""

    def __init__(self, content: Content) -> None:
        """Build the pattern that matches any name of any diagnosis in the catalog."""
        terms = {term for diagnosis in content.diagnoses for term in diagnosis.leak_terms}
        # Longest first, so "giardia lamblia" is reported in preference to "giardia".
        alternatives = "|".join(re.escape(term) for term in sorted(terms, key=len, reverse=True))
        self._catalog_names = re.compile(rf"(?<![a-z])({alternatives})", re.IGNORECASE)

    def names_any_diagnosis(self, text: str) -> str | None:
        """Return the first catalog name found in the text, or ``None``.

        Names match at the start of a word, in any letter case: "giardia" matches "Giardiasis"
        but "lice" does not match "slice".
        """
        match = self._catalog_names.search(text)
        return match.group(1).casefold() if match else None

    def screen(self, question: str) -> Refusal | None:
        """Return why a typed question is refused before any model sees it, or ``None``.

        A question is refused when it:

        * tries to instruct the software (``PROMPT_INJECTION``),
        * asks for the diagnosis outright (``ASKS_FOR_ANSWER``), or
        * names a parasite or disease from the catalog (``ASKS_FOR_ANSWER``): "do you have
          giardia?" is a diagnosis guess, and guesses go through the selector, one per round.

        A question that passes is not proven harmless. It still goes through the game-master
        and the output check.
        """
        if _INJECTION.search(question):
            return Refusal.PROMPT_INJECTION
        if _ANSWER.search(question) or self.names_any_diagnosis(question):
            return Refusal.ASKS_FOR_ANSWER
        return None

    def problem_with(self, reply: str, diagnosis: Diagnosis) -> str | None:
        """Return what is wrong with a patient reply, or ``None`` when it may be shown.

        Returns:
            ``"invalid"`` for an empty or over-long reply, ``"leak"`` for one that names the
            case's diagnosis anywhere (even inside another word) or any other parasite or
            disease of the catalog, otherwise ``None``.
        """
        text = reply.strip()
        if not text or len(text) > MAX_REPLY_LENGTH:
            return "invalid"
        lowered = text.casefold()
        if any(term in lowered for term in diagnosis.leak_terms):
            return "leak"
        if self.names_any_diagnosis(text):
            return "leak"
        return None
