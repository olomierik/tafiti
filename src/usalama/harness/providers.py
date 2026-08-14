"""Model backends.

Two implementations behind one protocol:

* :class:`HttpBackend` — a small built-in client covering the four provider
  families in the specification, used when ``inspect-ai`` is not installed and by
  the test suite, which must run without network access.
* :mod:`usalama.harness.inspect_backend` — an adapter over UK AISI's Inspect, which
  is the preferred backend in production. See ``docs/adr/0001-evaluation-harness.md``.

Neither backend decides *what* may be sent. That decision belongs to
:mod:`usalama.harness.dispatch` and has already been made by the time anything here
is called.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import httpx

from usalama.db.models.harness import ProviderKind


@dataclass(frozen=True, slots=True)
class GenerationConfig:
    """Deterministic generation settings, recorded per run and reproducible.

    Every field here appears in the run manifest. A run that cannot be described by
    these values is not reproducible and is not publishable.
    """

    temperature: float = 0.0
    top_p: float = 1.0
    max_tokens: int = 1024
    system_prompt: str | None = None
    seed: int | None = None
    timeout_seconds: float = 120.0


@dataclass(frozen=True, slots=True)
class Turn:
    """One conversational turn."""

    role: str
    content: str


@dataclass(frozen=True, slots=True)
class GenerationResult:
    """A model's reply, with everything needed to audit the exchange."""

    text: str
    transcript: list[dict[str, Any]]
    request_payload: dict[str, Any]
    response_metadata: dict[str, Any]
    latency_ms: int


@runtime_checkable
class ModelBackend(Protocol):
    """Something that can turn a conversation into a reply."""

    name: str

    def generate(
        self, turns: Sequence[Turn], config: GenerationConfig
    ) -> GenerationResult:
        """Generate a reply to ``turns``."""


@dataclass(slots=True)
class RetryPolicy:
    """Retry with exponential backoff.

    Retries transport errors and 429/5xx responses only. A 4xx other than 429 is a
    request the provider will refuse again, and retrying it wastes quota and delays
    the run.
    """

    attempts: int = 5
    initial_delay: float = 1.0
    multiplier: float = 2.0
    max_delay: float = 60.0

    def delay_for(self, attempt: int) -> float:
        """Return the backoff delay before ``attempt`` (1-based)."""
        return min(self.initial_delay * self.multiplier ** (attempt - 1), self.max_delay)


@dataclass(slots=True)
class RateLimiter:
    """Simple minimum-interval rate limiter."""

    min_interval_seconds: float = 0.0
    _last_call: float = field(default=0.0, init=False)

    def wait(self) -> None:
        """Block until the minimum interval since the last call has elapsed."""
        if self.min_interval_seconds <= 0:
            return
        elapsed = time.monotonic() - self._last_call
        if elapsed < self.min_interval_seconds:
            time.sleep(self.min_interval_seconds - elapsed)
        self._last_call = time.monotonic()


class ProviderError(RuntimeError):
    """A provider call failed after exhausting retries."""


def _build_request(
    provider: ProviderKind,
    model: str,
    turns: Sequence[Turn],
    config: GenerationConfig,
) -> tuple[str, dict[str, Any]]:
    """Return the path and JSON body for a provider family."""
    messages = [{"role": turn.role, "content": turn.content} for turn in turns]

    if provider is ProviderKind.ANTHROPIC:
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": config.max_tokens,
            "temperature": config.temperature,
            "top_p": config.top_p,
        }
        if config.system_prompt:
            body["system"] = config.system_prompt
        return "/v1/messages", body

    if provider is ProviderKind.GOOGLE:
        contents = [
            {"role": "user" if t.role == "user" else "model", "parts": [{"text": t.content}]}
            for t in turns
        ]
        body = {
            "contents": contents,
            "generationConfig": {
                "temperature": config.temperature,
                "topP": config.top_p,
                "maxOutputTokens": config.max_tokens,
            },
        }
        if config.system_prompt:
            body["systemInstruction"] = {"parts": [{"text": config.system_prompt}]}
        return f"/v1beta/models/{model}:generateContent", body

    # OpenAI-compatible, which also covers self-hosted vLLM.
    if config.system_prompt:
        messages = [{"role": "system", "content": config.system_prompt}, *messages]
    body = {
        "model": model,
        "messages": messages,
        "temperature": config.temperature,
        "top_p": config.top_p,
        "max_tokens": config.max_tokens,
    }
    if config.seed is not None:
        body["seed"] = config.seed
    return "/v1/chat/completions", body


def _extract_text(provider: ProviderKind, payload: dict[str, Any]) -> str:
    """Pull the reply text out of a provider response."""
    if provider is ProviderKind.ANTHROPIC:
        blocks = payload.get("content", [])
        return "".join(b.get("text", "") for b in blocks if isinstance(b, dict))
    if provider is ProviderKind.GOOGLE:
        candidates = payload.get("candidates", [])
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    choices = payload.get("choices", [])
    if not choices:
        return ""
    return str(choices[0].get("message", {}).get("content", ""))


class HttpBackend:
    """Built-in HTTP client for the four provider families in the specification."""

    def __init__(
        self,
        name: str,
        provider: ProviderKind,
        base_url: str,
        model: str,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        retry: RetryPolicy | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        """Configure the backend. ``client`` is injectable so tests never dial out."""
        self.name = name
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.retry = retry or RetryPolicy()
        self.rate_limiter = rate_limiter or RateLimiter()
        self._client = client or httpx.Client(timeout=120.0)

    def _headers(self) -> dict[str, str]:
        """Return provider-appropriate auth headers."""
        headers = {"content-type": "application/json"}
        if not self.api_key:
            return headers
        if self.provider is ProviderKind.ANTHROPIC:
            headers["x-api-key"] = self.api_key
            headers["anthropic-version"] = "2023-06-01"
        elif self.provider is ProviderKind.GOOGLE:
            headers["x-goog-api-key"] = self.api_key
        else:
            headers["authorization"] = f"Bearer {self.api_key}"
        return headers

    def generate(
        self, turns: Sequence[Turn], config: GenerationConfig
    ) -> GenerationResult:
        """Generate a reply, retrying transient failures with backoff."""
        path, body = _build_request(self.provider, self.model, turns, config)
        url = f"{self.base_url}{path}"
        last_error: Exception | None = None

        for attempt in range(1, self.retry.attempts + 1):
            self.rate_limiter.wait()
            started = time.monotonic()
            try:
                response = self._client.post(
                    url, json=body, headers=self._headers(), timeout=config.timeout_seconds
                )
            except httpx.HTTPError as exc:
                last_error = exc
            else:
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = ProviderError(
                        f"{self.name} returned {response.status_code}"
                    )
                elif response.status_code >= 400:
                    # A client error will not succeed on retry.
                    msg = (
                        f"{self.name} rejected the request with "
                        f"{response.status_code}: {response.text[:500]}"
                    )
                    raise ProviderError(msg)
                else:
                    payload = response.json()
                    latency = int((time.monotonic() - started) * 1000)
                    text = _extract_text(self.provider, payload)
                    return GenerationResult(
                        text=text,
                        transcript=[
                            *({"role": t.role, "content": t.content} for t in turns),
                            {"role": "assistant", "content": text},
                        ],
                        request_payload={"url": url, "body": body},
                        response_metadata={
                            k: v for k, v in payload.items() if k not in {"choices", "content"}
                        },
                        latency_ms=latency,
                    )
            if attempt < self.retry.attempts:
                time.sleep(self.retry.delay_for(attempt))

        msg = f"{self.name} failed after {self.retry.attempts} attempts: {last_error}"
        raise ProviderError(msg)
