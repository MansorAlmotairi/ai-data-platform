"""Thin, provider-agnostic LLM client for an OpenAI-compatible chat API (OpenRouter).

Responsibilities:
- retries with exponential backoff on transient errors (429, 5xx, timeouts)
- falling back to alternative models when the primary keeps failing
- toggling the model's "reasoning" (thinking) per call
- strict JSON responses with one repair attempt
- logging token usage and cost per call (data/llm_usage.jsonl)

The LLM never computes numbers for the user; it only plans, writes queries and words.
"""

from __future__ import annotations

import contextvars
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings, get_settings

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

# Which project the current calls belong to (set by the server around a job), logged with each call.
usage_project: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_project", default=None)


class LLMError(RuntimeError):
    """Raised when no model could produce a usable answer."""


@dataclass
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


class LLMClient:
    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self.settings = settings or get_settings()
        if not self.settings.llm_api_key:
            raise LLMError("LLM_API_KEY is missing. Put your key in the .env file.")
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=self.settings.llm_base_url.rstrip("/"),
            timeout=self.settings.llm_timeout_seconds,
            transport=transport,
            headers={
                "Authorization": f"Bearer {self.settings.llm_api_key}",
                "Content-Type": "application/json",
                "X-Title": "AI Data Analysis Platform",
            },
        )

    # ------------------------------------------------------------------ public

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        reasoning: bool = False,
        json_mode: bool = False,
        max_tokens: int = 4000,
        temperature: float = 0.0,
        purpose: str = "general",
    ) -> LLMResponse:
        """Send a chat request, trying the primary model then the fallbacks."""
        models = [self.settings.llm_model, *self.settings.fallback_models]
        errors: list[str] = []
        for model in dict.fromkeys(models):  # de-duplicate, keep order
            try:
                resp = self._call_with_retries(
                    model, messages, reasoning, json_mode, max_tokens, temperature
                )
            except LLMError as exc:
                errors.append(f"{model}: {exc}")
                continue
            self._log_usage(resp, purpose)
            return resp
        raise LLMError("All models failed -> " + " | ".join(errors))

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        reasoning: bool = False,
        max_tokens: int = 4000,
        purpose: str = "general",
    ) -> dict[str, Any]:
        """Ask for a JSON object. Retries once with the parse error if it is malformed."""
        resp = self.chat(
            messages, reasoning=reasoning, json_mode=True, max_tokens=max_tokens, purpose=purpose
        )
        try:
            return parse_json_object(resp.content)
        except ValueError as exc:
            repair = [
                *messages,
                {"role": "assistant", "content": resp.content},
                {
                    "role": "user",
                    "content": f"Your reply was not valid JSON ({exc}). "
                    "Reply again with ONLY one valid JSON object, no prose, no code fences.",
                },
            ]
            resp2 = self.chat(
                repair, reasoning=False, json_mode=True, max_tokens=max_tokens, purpose=purpose
            )
            return parse_json_object(resp2.content)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ----------------------------------------------------------------- private

    def _call_with_retries(
        self,
        model: str,
        messages: list[dict[str, str]],
        reasoning: bool,
        json_mode: bool,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "reasoning": {"enabled": reasoning},
            "usage": {"include": True},
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        last_error = "unknown error"
        for attempt in range(self.settings.llm_max_retries + 1):
            if attempt:
                self._sleep(min(2**attempt, 20))
            started = time.perf_counter()
            try:
                r = self._http.post("/chat/completions", json=body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"network error: {exc.__class__.__name__}"
                continue

            if r.status_code in RETRYABLE_STATUS:
                last_error = f"HTTP {r.status_code}"
                continue
            if r.status_code >= 400:
                # Auth / bad request / unknown model: retrying will not help.
                raise LLMError(f"HTTP {r.status_code}: {_error_message(r)}")

            data = r.json()
            if "error" in data:  # OpenRouter may return 200 with an upstream error
                last_error = f"provider error: {data['error'].get('message', data['error'])}"
                continue
            choice = (data.get("choices") or [{}])[0]
            content = (choice.get("message") or {}).get("content") or ""
            if not content.strip():
                last_error = f"empty reply (finish_reason={choice.get('finish_reason')})"
                continue

            usage = data.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            return LLMResponse(
                content=content,
                model=data.get("model", model),
                prompt_tokens=usage.get("prompt_tokens", 0) or 0,
                completion_tokens=usage.get("completion_tokens", 0) or 0,
                reasoning_tokens=details.get("reasoning_tokens", 0) or 0,
                cost_usd=float(usage.get("cost", 0) or 0),
                latency_s=round(time.perf_counter() - started, 3),
                raw=data,
            )
        raise LLMError(last_error)

    def _log_usage(self, resp: LLMResponse, purpose: str) -> None:
        path: Path = self.settings.usage_log_path
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "purpose": purpose,
            "project_id": usage_project.get(),
            "model": resp.model,
            "prompt_tokens": resp.prompt_tokens,
            "completion_tokens": resp.completion_tokens,
            "reasoning_tokens": resp.reasoning_tokens,
            "cost_usd": resp.cost_usd,
            "latency_s": resp.latency_s,
        }
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------- helpers

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from a model reply, tolerating code fences or stray prose."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object found") from None
        try:
            value = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON: {exc.msg}") from None
    if not isinstance(value, dict):
        raise ValueError("JSON is not an object")
    return value


def _error_message(r: httpx.Response) -> str:
    try:
        err = r.json().get("error", {})
        return err.get("message", str(err)) if isinstance(err, dict) else str(err)
    except ValueError:
        return r.text[:200]
