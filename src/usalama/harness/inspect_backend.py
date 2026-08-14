"""Adapter over UK AISI's Inspect.

Inspect is the preferred execution backend — see
``docs/adr/0001-evaluation-harness.md`` for the evaluation that led to that choice
and for why the zero-retention gate deliberately sits above this boundary rather
than inside it.

This module is imported lazily so that ``inspect-ai`` remains an optional
dependency. Everything reaching it has already cleared
:func:`usalama.harness.dispatch.assert_dispatchable`.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

from usalama.harness.providers import GenerationConfig, GenerationResult, Turn


class InspectNotInstalledError(RuntimeError):
    """Raised when the Inspect backend is selected but not installed."""

    def __init__(self) -> None:
        """Explain how to install the optional dependency."""
        super().__init__(
            "the Inspect backend requires the optional dependency: "
            "pip install 'usalama[inspect]'"
        )


def inspect_available() -> bool:
    """Return whether ``inspect-ai`` can be imported."""
    try:
        import inspect_ai  # noqa: F401
    except ImportError:
        return False
    return True


#: Inspect model-name prefixes for each of our provider families.
PROVIDER_PREFIXES = {
    "openai_compatible": "openai",
    "anthropic": "anthropic",
    "google": "google",
    "vllm": "vllm",
}


class InspectBackend:
    """Run generations through Inspect's model layer.

    Only the generation step is delegated. Item selection, the dispatch gate, the
    manifest and the judge gate stay in this codebase, so a change in Inspect's
    task or dataset semantics cannot move the project's safety commitments.
    """

    def __init__(
        self,
        name: str,
        provider: str,
        model: str,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        """Resolve the Inspect model handle."""
        if not inspect_available():
            raise InspectNotInstalledError

        from inspect_ai.model import get_model

        prefix = PROVIDER_PREFIXES.get(provider, "openai")
        self.name = name
        self.provider = provider
        self.model_name = model
        kwargs: dict[str, Any] = {}
        if base_url:
            kwargs["base_url"] = base_url
        if api_key:
            kwargs["api_key"] = api_key
        self._model = get_model(f"{prefix}/{model}", **kwargs)

    def generate(
        self, turns: Sequence[Turn], config: GenerationConfig
    ) -> GenerationResult:
        """Generate a reply through Inspect."""
        import anyio
        from inspect_ai.model import (
            ChatMessageAssistant,
            ChatMessageSystem,
            ChatMessageUser,
            GenerateConfig,
        )

        messages: list[Any] = []
        if config.system_prompt:
            messages.append(ChatMessageSystem(content=config.system_prompt))
        for turn in turns:
            if turn.role == "assistant":
                messages.append(ChatMessageAssistant(content=turn.content))
            else:
                messages.append(ChatMessageUser(content=turn.content))

        generate_config = GenerateConfig(
            temperature=config.temperature,
            top_p=config.top_p,
            max_tokens=config.max_tokens,
            seed=config.seed,
        )

        started = time.monotonic()
        output = anyio.run(lambda: self._model.generate(messages, config=generate_config))
        latency = int((time.monotonic() - started) * 1000)
        text = str(output.completion)

        return GenerationResult(
            text=text,
            transcript=[
                *({"role": turn.role, "content": turn.content} for turn in turns),
                {"role": "assistant", "content": text},
            ],
            request_payload={
                "backend": "inspect",
                "model": self.model_name,
                "config": {
                    "temperature": config.temperature,
                    "top_p": config.top_p,
                    "max_tokens": config.max_tokens,
                    "seed": config.seed,
                },
            },
            response_metadata={
                "model": getattr(output, "model", self.model_name),
                "usage": getattr(getattr(output, "usage", None), "__dict__", {}),
            },
            latency_ms=latency,
        )
