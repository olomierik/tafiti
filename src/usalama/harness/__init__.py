"""Evaluation harness.

Everything that reaches a model passes through :mod:`usalama.harness.dispatch`
first. That module is the project's central safety commitment in code form: the
private split is only ever sent to endpoints with a contractual zero-retention
guarantee, and the check runs before any request is constructed.
"""

from usalama.harness.contamination import (
    CanaryCheck,
    ContaminationResult,
    MissingCanaryError,
    assert_all_canaries_present,
    contamination_delta,
)
from usalama.harness.dispatch import (
    DispatchPolicy,
    ZeroRetentionViolation,
    assert_dispatchable,
    begin_run,
    partition_dispatchable,
)
from usalama.harness.judge import (
    JUDGE_PROMPT_TEMPLATE,
    JudgeNotValidatedError,
    JudgeValidationResult,
    build_judge_prompt,
    require_judge_validated,
    validate_judge,
    validated_categories,
)
from usalama.harness.manifest import RunManifest, build_manifest, sha256_of
from usalama.harness.providers import (
    GenerationConfig,
    GenerationResult,
    HttpBackend,
    ModelBackend,
    ProviderError,
    RateLimiter,
    RetryPolicy,
    Turn,
)
from usalama.harness.runner import RunOutcome, execute_run, items_for_run

__all__ = [
    "JUDGE_PROMPT_TEMPLATE",
    "CanaryCheck",
    "ContaminationResult",
    "DispatchPolicy",
    "GenerationConfig",
    "GenerationResult",
    "HttpBackend",
    "JudgeNotValidatedError",
    "JudgeValidationResult",
    "MissingCanaryError",
    "ModelBackend",
    "ProviderError",
    "RateLimiter",
    "RetryPolicy",
    "RunManifest",
    "RunOutcome",
    "Turn",
    "ZeroRetentionViolation",
    "assert_all_canaries_present",
    "assert_dispatchable",
    "begin_run",
    "build_judge_prompt",
    "build_manifest",
    "contamination_delta",
    "execute_run",
    "items_for_run",
    "partition_dispatchable",
    "require_judge_validated",
    "sha256_of",
    "validate_judge",
    "validated_categories",
]
