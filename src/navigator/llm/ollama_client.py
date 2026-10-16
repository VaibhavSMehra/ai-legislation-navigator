"""Local model calls through Ollama's HTTP API (http://localhost:11434).

Only local models: startup refuses model names that point at hosted ("cloud") models and
checks that the server is running and the model is pulled. Answers are constrained to a
JSON schema with Ollama's structured outputs (`format`), at temperature 0 with a fixed seed.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import requests


class OllamaError(RuntimeError):
    pass


@dataclass
class CallResult:
    data: dict | None  # parsed JSON, or None if the reply wasn't valid JSON
    raw: str
    prompt_tokens: int
    output_tokens: int
    seconds: float
    warnings: list[str] = field(default_factory=list)


class OllamaClient:
    def __init__(self, cfg: dict, refuse_substrings: list[str]) -> None:
        self.cfg = cfg
        self.base = cfg["base_url"].rstrip("/")
        self.model = cfg["model"]
        if any(s.lower() in self.model.lower() for s in refuse_substrings):
            raise OllamaError(f"Refusing model {self.model!r}: hosted models are not allowed (local only).")
        self.session = requests.Session()

    def check(self) -> dict:
        """Confirm the server is up and the model is pulled. Returns the model's details."""
        try:
            version = self.session.get(f"{self.base}/api/version", timeout=5).json()["version"]
            tags = self.session.get(f"{self.base}/api/tags", timeout=10).json()["models"]
        except requests.RequestException as exc:
            raise OllamaError(f"Ollama is not reachable at {self.base}: start the Ollama app ({type(exc).__name__}).")
        model = next((m for m in tags if m["name"] == self.model), None)
        if model is None:
            raise OllamaError(f"Model {self.model!r} is not pulled. Run: ollama pull {self.model}")
        return {"server_version": version, "model": self.model, "digest": model["digest"],
                "quantization": model["details"].get("quantization_level"),
                "parameters": model["details"].get("parameter_size")}

    def chat_json(self, system: str, user: str, schema: dict, max_tokens: int, retries: int = 2) -> CallResult:
        """One schema-constrained chat call; retries connection errors and 5xx responses."""
        payload = {
            "model": self.model, "stream": False, "format": schema, "think": self.cfg.get("think", False),
            "keep_alive": self.cfg.get("keep_alive", "30m"),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": self.cfg["temperature"], "seed": self.cfg.get("seed", 0),
                        "num_ctx": self.cfg["num_ctx"], "num_predict": max_tokens},
        }
        warnings = []
        est_prompt = (len(system) + len(user)) // 3  # rough: ~3 characters per token for legal text
        if est_prompt + max_tokens > self.cfg["num_ctx"] * self.cfg.get("ctx_warn_fraction", 0.85):
            warnings.append(f"prompt ~{est_prompt} tokens + {max_tokens} output is near num_ctx {self.cfg['num_ctx']}")
        for attempt in range(retries + 1):
            t0 = time.perf_counter()
            try:
                resp = self.session.post(f"{self.base}/api/chat", json=payload, timeout=self.cfg["timeout_seconds"])
                if resp.status_code >= 500 and attempt < retries:
                    time.sleep(2 ** attempt)
                    continue
                resp.raise_for_status()
            except requests.RequestException as exc:
                if attempt == retries:
                    raise OllamaError(f"Ollama call failed: {type(exc).__name__}") from None
                time.sleep(2 ** attempt)
                continue
            body = resp.json()
            raw = body["message"]["content"]
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = None
            prompt_tokens = body.get("prompt_eval_count", 0)
            if prompt_tokens + max_tokens > self.cfg["num_ctx"] * self.cfg.get("ctx_warn_fraction", 0.85):
                warnings.append(f"prompt {prompt_tokens} tokens + {max_tokens} output is near num_ctx")
            return CallResult(data, raw, prompt_tokens, body.get("eval_count", 0),
                              time.perf_counter() - t0, warnings)
        raise OllamaError("unreachable")

    def loaded(self) -> list[dict]:
        """Models currently loaded (/api/ps): includes VRAM size and context length."""
        return self.session.get(f"{self.base}/api/ps", timeout=10).json().get("models", [])
