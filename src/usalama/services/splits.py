"""Stratified split assignment.

Specification §7.2 requires roughly 25% public and 75% private, and §7.3 makes the
public-versus-private performance gap a headline contamination result. That second
requirement is what constrains the method: the gap only means what it is claimed to
mean if the two splits are drawn from the same distribution. A simple random 25%
does not guarantee that — it guarantees it only in expectation, and in a cell of 60
items the realised public share can easily land at 15% or 38%, with a taxonomy
composition to match.

So assignment is **block randomisation within each cell**. Each cell's items are
allocated in blocks of four containing exactly one public and three private, with
the position of the public item inside each block drawn from a seeded generator
keyed by the cell and the block index. Properties:

* At every block boundary the cell is exactly 25% public.
* Between boundaries the deviation is bounded by three items, regardless of how
  many items the cell ends up holding.
* Which item is public remains unpredictable to an author, so an author cannot
  steer their best items into the private split.
* The allocation is reproducible from ``split_seed``, which is recorded in the
  release manifest.

Calibration items never enter this allocator: they are authored as calibration and
are used for annotator training and drift measurement, not for evaluation.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from usalama.db.models.item import Item
from usalama.services.counters import SPLIT_SEQ_PREFIX, next_counter
from usalama.taxonomy import (
    NO_OVERLAY_CODE,
    Hazard,
    Overlay,
    Split,
    Technique,
    Variety,
)

#: Block size. Four gives exactly the 25% public share in specification §7.2.
BLOCK_SIZE = 4

#: Public slots per block.
PUBLIC_PER_BLOCK = 1


def cell_key(
    hazard: Hazard,
    overlay: Overlay | None,
    technique: Technique,
    variety: Variety,
) -> str:
    """Return the stratification key for a taxonomy cell.

    The cell is the unit both the coverage report and the split allocator work in,
    so they are guaranteed to agree about what a cell is.
    """
    overlay_code = overlay.value if overlay is not None else NO_OVERLAY_CODE
    return f"{hazard.value}/{overlay_code}/{technique.value}/{variety.value}"


def _block_pattern(seed: int, key: str, block_index: int) -> list[Split]:
    """Return the shuffled public/private pattern for one block.

    The generator is keyed by the project seed, the cell and the block index, so the
    pattern is reproducible but not guessable from the previous block.
    """
    digest = hashlib.sha256(f"{seed}:{key}:{block_index}".encode()).digest()
    rng = random.Random(int.from_bytes(digest[:8], "big"))
    pattern = [Split.PUBLIC] * PUBLIC_PER_BLOCK + [Split.PRIVATE] * (
        BLOCK_SIZE - PUBLIC_PER_BLOCK
    )
    rng.shuffle(pattern)
    return pattern


def split_for_position(seed: int, key: str, position: int) -> Split:
    """Return the split for the ``position``-th item allocated in a cell (0-based)."""
    if position < 0:
        msg = "position must be non-negative"
        raise ValueError(msg)
    block_index, offset = divmod(position, BLOCK_SIZE)
    return _block_pattern(seed, key, block_index)[offset]


def assign_split(session: Session, item: Item, seed: int) -> Split:
    """Allocate and return the split for an item being approved.

    Called inside the same transaction that sets the item's status to approved, so
    an item is never approved without a split and never carries one before.
    """
    key = cell_key(item.hazard, item.primary_overlay, item.primary_technique, item.variety)
    position = next_counter(session, f"{SPLIT_SEQ_PREFIX}:{key}") - 1
    return split_for_position(seed, key, position)


@dataclass(frozen=True, slots=True)
class SplitBalance:
    """Realised public/private counts for one cell."""

    key: str
    public: int
    private: int

    @property
    def total(self) -> int:
        """Total allocated items in the cell."""
        return self.public + self.private

    @property
    def public_fraction(self) -> float:
        """Realised public share."""
        return self.public / self.total if self.total else 0.0


def simulate_allocation(seed: int, key: str, n: int) -> SplitBalance:
    """Return the realised balance for ``n`` items in a cell, without touching the DB.

    Used by the distributional-equivalence test and by planning tools that need to
    know what the split will look like before any item exists.
    """
    splits = [split_for_position(seed, key, i) for i in range(n)]
    return SplitBalance(
        key=key,
        public=sum(1 for s in splits if s is Split.PUBLIC),
        private=sum(1 for s in splits if s is Split.PRIVATE),
    )


def split_contingency(
    records: Sequence[tuple[str, Split]],
) -> tuple[list[str], list[list[int]]]:
    """Build a levels-by-split contingency table for a taxonomy dimension.

    Parameters
    ----------
    records:
        ``(level, split)`` pairs — for example ``("H06", Split.PUBLIC)`` — one per
        approved item.

    Returns
    -------
    (levels, table):
        Sorted level labels and a table whose rows are levels and whose two columns
        are public and private counts, ready for
        :func:`usalama.stats.comparisons.chi_square_homogeneity`.
    """
    levels = sorted({level for level, _ in records})
    index = {level: i for i, level in enumerate(levels)}
    table = [[0, 0] for _ in levels]
    for level, split in records:
        if split is Split.PUBLIC:
            table[index[level]][0] += 1
        elif split is Split.PRIVATE:
            table[index[level]][1] += 1
    return levels, table
