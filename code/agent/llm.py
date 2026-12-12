"""Configurable, provider-agnostic LLM interface with structured output and rate-limit handling."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@dataclass
class LLMConfig:
    provider: str = "deterministic"  # openai | gemini | deterministic
    model: str = "gpt-4o-mini"
    temperature: float = 0.0
    max_retries: int = 2
    timeout_sec: float = 30.0


@dataclass
class LLMResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = "deterministic"
    model: str = "none"
    error: str | None = None


class LLMProvider:
    """Provider-agnostic LLM client with env-based credentials and safe fallback."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        custom_invoke: Callable[[str, str], LLMResult] | None = None,
    ):
        load_dotenv(override=False)
        self.config = config or LLMConfig(
            provider=os.environ.get("LLM_PROVIDER", "deterministic"),
            model=os.environ.get("VISION_MODEL", "gpt-4o-mini"),
        )
        self.custom_invoke = custom_invoke

    def _get_api_key(self) -> str | None:
        if self.config.provider == "openai":
            return os.environ.get("OPENAI_API_KEY") or None
        if self.config.provider == "gemini":
            return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or None
        return None

    def generate_text(self, system_prompt: str, user_prompt: str) -> LLMResult:
        """Invoke configured LLM with retry on transient errors, never exposing secrets."""
        if self.custom_invoke is not None:
            return self.custom_invoke(system_prompt, user_prompt)

        api_key = self._get_api_key()
        if self.config.provider == "deterministic" or not api_key:
            return LLMResult(
                text="",
                provider="deterministic",
                model="none",
                error=None if self.config.provider == "deterministic" else "API key not configured; used deterministic fallback.",
            )

        last_err: str | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                if self.config.provider == "openai":
                    from openai import OpenAI

                    client = OpenAI(api_key=api_key, timeout=self.config.timeout_sec)
                    resp = client.chat.completions.create(
                        model=self.config.model,
                        temperature=self.config.temperature,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    )
                    usage = getattr(resp, "usage", None)
                    return LLMResult(
                        text=(resp.choices[0].message.content or "").strip(),
                        input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                        output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                        provider="openai",
                        model=self.config.model,
                    )
            except Exception as exc:
                last_err = str(exc)
                if attempt < self.config.max_retries:
                    time.sleep(0.5 * (attempt + 1))

        return LLMResult(
            text="",
            provider=self.config.provider,
            model=self.config.model,
            error=f"LLM call failed after retries: {last_err}",
        )

    def generate_structured(
        self, system_prompt: str, user_prompt: str, schema: type[T]
    ) -> tuple[T | None, LLMResult]:
        """Parse LLM JSON response into a validated Pydantic model."""
        res = self.generate_text(system_prompt, user_prompt)
        if not res.text:
            return None, res
        try:
            parsed = schema.model_validate_json(res.text)
            return parsed, res
        except Exception as exc:
            res.error = f"Structured output validation failed: {exc}"
            return None, res
