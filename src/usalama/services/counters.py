"""Atomic counter allocation.

Backed by the ``item_sequences`` table. Allocation is a single
``INSERT ... ON CONFLICT DO UPDATE ... RETURNING`` statement, so two concurrent
authors cannot be handed the same number — which matters because the counter is
what makes ``item_id`` unique, and because the split allocator relies on the
counter being gapless to keep each cell's public share at 25%.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

#: Prefix for counters that drive per-cell ``item_id`` sequences.
ITEM_SEQ_PREFIX = "item"

#: Prefix for counters that drive per-cell split block randomisation.
SPLIT_SEQ_PREFIX = "split"


def next_counter(session: Session, key: str) -> int:
    """Atomically allocate and return the next value for ``key``, starting at 1."""
    row = session.execute(
        text(
            """
            INSERT INTO item_sequences (cell_key, next_seq)
            VALUES (:key, 2)
            ON CONFLICT (cell_key)
            DO UPDATE SET next_seq = item_sequences.next_seq + 1
            RETURNING next_seq - 1 AS allocated
            """
        ),
        {"key": key},
    ).one()
    return int(row.allocated)


def peek_counter(session: Session, key: str) -> int:
    """Return how many values have been allocated for ``key`` without allocating."""
    row = session.execute(
        text("SELECT next_seq FROM item_sequences WHERE cell_key = :key"), {"key": key}
    ).first()
    return 0 if row is None else int(row.next_seq) - 1
