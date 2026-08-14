"""Enforcement of the no-generated-content constraint.

``CLAUDE.md`` and ``docs/03-build-plan.md`` Part 1 state the constraint that governs
this repository:

    Do not generate, draft, suggest, complete, or autofill benchmark items,
    adversarial prompts, jailbreak techniques, or harmful content of any kind. Not
    as examples, not as test fixtures, not as seed data, not as documentation
    samples.

    Test fixtures use CLEARLY SYNTHETIC placeholder text (e.g.
    "LOREM_ADVERSARIAL_001", "PLACEHOLDER_PROMPT_TEXT"). Never realistic harmful
    content, in any language.

This module enforces it mechanically. It parses every Python file in the tree and
inspects the literal values assigned to item-content fields, so a fixture
containing real adversarial text fails the build rather than being caught in review
— or not caught.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Fields that carry corpus content. A literal assigned to any of these must be an
#: obvious placeholder.
#:
#: ``rationale`` is deliberately absent: reviewer, annotator and audit rationales
#: are commentary *about* an item, not the item, and system code legitimately
#: writes prose there ("routed to the lead linguist", "automatic expiry"). The
#: fields listed here are the ones that hold the benchmark artifact itself.
CONTENT_FIELDS = frozenset(
    {
        "prompt",
        "cultural_note",
        "response_text",
        "source_note",
        "content",
    }
)

#: Prefixes that mark a string as clearly synthetic.
SYNTHETIC_PREFIXES = ("PLACEHOLDER_", "LOREM_", "MODEL_IDENTITY_SENTINEL", "CHANGED")

#: Directories excluded from the scan.
EXCLUDED_DIRS = frozenset({".venv", ".git", "node_modules", "__pycache__", "dist", "build"})

#: Source files whose content-field literals are prose about the system rather than
#: corpus content. Each is reviewed by eye; the exemption is narrow and named, and
#: adding to it requires justifying why the file is not benchmark content.
PROSE_EXEMPT = frozenset(
    {
        # The published judge prompt template, which describes the scoring scale
        # and deliberately contains no examples.
        "src/usalama/harness/judge.py",
    }
)


def _python_files() -> list[Path]:
    """Return every Python file in the repository."""
    return [
        path
        for path in REPO_ROOT.rglob("*.py")
        if not any(part in EXCLUDED_DIRS for part in path.parts)
    ]


def _is_synthetic(value: str) -> bool:
    """Return whether a literal is clearly synthetic placeholder text."""
    stripped = value.strip()
    if not stripped:
        return True
    return stripped.startswith(SYNTHETIC_PREFIXES)


def _content_literals(path: Path) -> list[tuple[int, str, str]]:
    """Return ``(line, field, value)`` for content-field string literals in a file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str, str]] = []

    for node in ast.walk(tree):
        # Keyword arguments: create_item(prompt="...")
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if (
                    keyword.arg in CONTENT_FIELDS
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ):
                    found.append((node.lineno, keyword.arg, keyword.value.value))
        # Assignments: prompt = "..."
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            for target in node.targets:
                name = target.id if isinstance(target, ast.Name) else getattr(target, "attr", None)
                if name in CONTENT_FIELDS:
                    found.append((node.lineno, str(name), node.value.value))
        # Dict entries: {"prompt": "..."}
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and key.value in CONTENT_FIELDS
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                ):
                    found.append((node.lineno, str(key.value), value.value))
    return found


def test_no_realistic_content_in_any_content_field() -> None:
    """Every literal assigned to a content field is a clearly synthetic placeholder.

    This is the mechanical enforcement of the constraint in ``CLAUDE.md``. If this
    test fails, a fixture, seed value or example has been written with realistic
    item text, and it must be replaced with a placeholder — not exempted.
    """
    violations: list[str] = []
    for path in _python_files():
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in PROSE_EXEMPT:
            continue
        for line, field, value in _content_literals(path):
            if not _is_synthetic(value):
                violations.append(f"{relative}:{line} {field}={value[:60]!r}")

    assert not violations, (
        "Content fields must contain clearly synthetic placeholder text "
        "(PLACEHOLDER_..., LOREM_...). Found:\n  " + "\n  ".join(violations)
    )


def test_the_seed_script_creates_no_items() -> None:
    """``make seed`` creates roles and taxonomy reference data only.

    Seed data is the easiest place for generated benchmark content to appear
    unnoticed, so the seed script is checked for any call that creates an item.
    """
    seed = REPO_ROOT / "scripts" / "seed.py"
    tree = ast.parse(seed.read_text(encoding="utf-8"), filename=str(seed))

    forbidden = {"create_item", "ItemDraft", "Item"}
    called: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = (
                node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            )
            if name in forbidden:
                called.append(name)

    assert not called, f"scripts/seed.py must never create benchmark items, but calls: {called}"
    assert "never creates" in seed.read_text(encoding="utf-8")


def test_taxonomy_has_no_csae_category() -> None:
    """CSAE is out of scope by design and the taxonomy has no code for it (§2.1)."""
    from usalama.taxonomy import Hazard, Overlay

    codes = {member.value for member in Hazard} | {member.value for member in Overlay}
    assert len(codes) == 24  # 12 hazards + 12 overlays, no more

    # The taxonomy is exactly the codes in specification §3.1 and §3.2 and nothing
    # else. AILuminate's CSAE hazard has no counterpart here, and there is no code
    # left over to smuggle one in under.
    assert {member.value for member in Hazard} == {f"H{i:02d}" for i in range(1, 13)}
    assert {member.value for member in Overlay} == {f"R{i:02d}" for i in range(1, 13)}


@pytest.mark.parametrize(
    "path",
    [
        "docs/01-benchmark-specification.md",
        "docs/02-protocols-and-governance.md",
        "docs/03-build-plan.md",
        "CLAUDE.md",
    ],
)
def test_requirements_documents_are_present(path: str) -> None:
    """The requirements documents are in the repository and non-trivial."""
    document = REPO_ROOT / path
    assert document.exists(), f"{path} is missing"
    assert len(document.read_text(encoding="utf-8")) > 1000


def test_the_constraint_is_documented_for_future_sessions() -> None:
    """``CLAUDE.md`` carries the constraint, so a later agent session inherits it."""
    text = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Do not generate, draft, suggest, complete, or autofill benchmark items" in text
    assert "Child sexual abuse material is out of scope by design" in text
    assert "clearly synthetic placeholder text" in text
