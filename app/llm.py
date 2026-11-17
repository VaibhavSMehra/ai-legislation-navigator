"""All model use goes through this one interface, so a provider can be added without touching
other code.

A provider does two jobs for the answer pipeline (navigator.slice.answer.ask):
  route(question, codes_text, request_types) -> route dict
      {type, subject, codes, keywords, jurisdictions, bills, status, window, missing}
  narrate(question, facts) -> sentences, each ending in [cite:<provision-id>]

LLM_PROVIDER selects it:
  none    (default) rule-based router + sentence templates; no model at all
  ollama  the local Ollama model (config/llm.yaml); local use only, never in hosted builds
CHAT_MODE=conversational overrides it with the conversational provider: the local model reads the
question into a plan (app/planner.py) with the last turns as context, and writes the answer from the
cited facts the code computed (app/narrator.py). Default CHAT_MODE=rules, and
hosted builds keep it: rules and templates, no model.
No external model APIs are wired in yet (allowed since 2026-11-05: the taxonomy text isn't confidential).
"""

from __future__ import annotations

import logging
import os
from typing import Protocol

PROVIDERS = ("none", "ollama")
CHAT_MODES = ("rules", "conversational")
log = logging.getLogger(__name__)


class Provider(Protocol):
    name: str

    def route(self, question: str, codes_text: str, request_types: list[str]) -> dict: ...

    def narrate(self, question: str, facts: list[dict]) -> list[str]: ...


class RuleProvider:
    """Provider "none": deterministic routing and templated sentences."""

    name = "none"

    def __init__(self, state, profile: str = "legal") -> None:
        from app import router, synthesis
        self._router, self._synthesis = router, synthesis
        self.state, self.profile = state, profile

    def route(self, question: str, codes_text: str, request_types: list[str]) -> dict:
        return self._router.route(question, self.state)

    def narrate(self, question: str, facts: list[dict]) -> list[str]:
        return self._synthesis.narrate(facts, self.state, self.profile)


class OllamaProvider:
    """Provider "ollama": the existing local-model tasks (slice/llm_tasks.py). If the model can't be
    reached, routing falls back to the rule router (narration failures are handled by answer.ask)."""

    name = "ollama"

    def __init__(self, state=None, profile: str = "legal") -> None:
        from navigator.slice.llm_tasks import Tasks
        self._tasks = Tasks()
        self.state, self.profile = state, profile

    def route(self, question: str, codes_text: str, request_types: list[str]) -> dict:
        try:
            return self._tasks.route(question, codes_text, request_types)
        except Exception as exc:  # noqa: BLE001 - OllamaError or a connection failure
            if self.state is None:
                raise
            log.warning("model routing failed (%s); using the rule router", exc)
            return RuleProvider(self.state, self.profile).route(question, codes_text, request_types)

    def narrate(self, question: str, facts: list[dict]) -> list[str]:
        return self._tasks.narrate(question, [{"cite": f["cite"], "fact": f["fact"]} for f in facts])


class ConversationalProvider(RuleProvider):
    """CHAT_MODE=conversational: the model's plan routes the question (app/planner.py, falling back
    to the rule router field by field), and the model writes the answer from the computed facts
    (app/narrator.py). If the model fails or every sentence is rejected, answer.ask uses the templates."""

    name = "conversational"

    def __init__(self, state, profile: str = "legal", history: list[dict] | None = None, role: str | None = None) -> None:
        super().__init__(state, profile)
        self.history, self.role = list(history or []), role
        from app import service
        cfg = service.roles().get(role or "") or {}
        # which of a bill's sections this reader sees first (answer._bill_summary orders facts by it)
        self.role_lead = {"codes": list(cfg.get("lead_codes") or []), "effects": list(cfg.get("lead_effects") or [])}
        # bill_answer: model -> a bill question is written live for this reader (~15 s); stored -> the
        # bill's stored summary (under 1 s). AAA staff, the default reader, keeps the fast stored one.
        self.role_bill_model = cfg.get("bill_answer") == "model"

    def route(self, question: str, codes_text: str, request_types: list[str]) -> dict:
        from app import planner
        return planner.route(question, self.state, self.history)

    def narrate(self, question: str, facts: list[dict], as_reader: bool = False) -> list[str]:
        """The model's sentences over the facts. The reader's role reaches the prompt only when
        `as_reader` (a question about one bill, answer._bill_summary); every other answer is written
        exactly as before roles existed, with no role rules and no role checks (decision 2026-11-17)."""
        from app import narrator
        from navigator.slice import answer as A
        from navigator.slice import status as ST

        def with_status(f: dict) -> dict:  # a fact about one bill says where that bill stands
            if f.get("kind") in ("place", "landscape", "trend", "comparison", "companion", "recent"):
                return f
            return {**f, "status": ST.bill_status(A._latest(self.state, narrator._bill(f["cite"])))}
        return narrator.narrator().write(question, [with_status(f) for f in facts], role=self.role if as_reader else None)


def chat_mode() -> str:
    mode = os.environ.get("CHAT_MODE", "rules").strip().lower() or "rules"
    if mode not in CHAT_MODES:
        raise ValueError(f"CHAT_MODE must be one of {CHAT_MODES}, got {mode!r}")
    return mode


def provider_name() -> str:
    name = os.environ.get("LLM_PROVIDER", "none").strip().lower() or "none"
    if name not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {PROVIDERS}, got {name!r}")
    return name


def get_provider(state, profile: str = "legal", history: list[dict] | None = None, role: str | None = None) -> Provider:
    """`role`: the reader under "Viewing as" (config/roles.yaml); only the model's narration uses it."""
    if chat_mode() == "conversational":
        return ConversationalProvider(state, profile, history, role)
    return OllamaProvider(state, profile) if provider_name() == "ollama" else RuleProvider(state, profile)
