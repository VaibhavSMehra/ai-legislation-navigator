"""All model use goes through this one interface, so a provider can be added without touching
other code.

A provider does two jobs for the answer pipeline (navigator.slice.answer.ask):
  route(question, codes_text, request_types) -> route dict
      {type, subject, codes, keywords, jurisdictions, bills, status, window, missing}
  narrate(question, facts) -> sentences, each ending in [cite:<provision-id>]

LLM_PROVIDER selects it:
  none    (default) rule-based router + sentence templates; no model at all
  ollama  the local Ollama model (config/llm.yaml); local use only, never in hosted builds
No external model APIs are wired in: none may be called until AAA approves taxonomy use.
"""

from __future__ import annotations

import os
from typing import Protocol

PROVIDERS = ("none", "ollama")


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
    """Provider "ollama": the existing local-model tasks (slice/llm_tasks.py)."""

    name = "ollama"

    def __init__(self) -> None:
        from navigator.slice.llm_tasks import Tasks
        self._tasks = Tasks()

    def route(self, question: str, codes_text: str, request_types: list[str]) -> dict:
        return self._tasks.route(question, codes_text, request_types)

    def narrate(self, question: str, facts: list[dict]) -> list[str]:
        return self._tasks.narrate(question, [{"cite": f["cite"], "fact": f["fact"]} for f in facts])


def provider_name() -> str:
    name = os.environ.get("LLM_PROVIDER", "none").strip().lower() or "none"
    if name not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {PROVIDERS}, got {name!r}")
    return name


def get_provider(state, profile: str = "legal") -> Provider:
    return OllamaProvider() if provider_name() == "ollama" else RuleProvider(state, profile)
