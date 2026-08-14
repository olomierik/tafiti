"""Integrity guarantees enforced by the database rather than by application code.

Four properties the build plan requires to hold regardless of what the application
does:

1. ``items.item_id`` is derived from the taxonomy fields and a sequence, so it can
   never disagree with them. PostgreSQL will not accept a generated column here
   because casting an enum to text is only STABLE, so the derivation is a
   ``BEFORE INSERT OR UPDATE`` trigger paired with the grammar CHECK declared on
   the table.
2. An approved item cannot be updated or deleted. Corrections create a new item
   carrying ``supersedes_item_id`` and a stated reason.
3. A review cannot be edited or deleted once recorded.
4. ``audit_events`` is append-only.

Revision ID: 0002_integrity_guarantees
Revises: 0001_initial_schema
Create Date: 2026-08-14
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_integrity_guarantees"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


SET_ITEM_ID = """
CREATE OR REPLACE FUNCTION usalama_items_set_item_id() RETURNS trigger AS $$
BEGIN
    IF NEW.kind = 'benign' THEN
        -- Benign companions encode the hazard only, matching the
        -- paired_benign_id grammar in specification section 4 (USLB-SW-H06-00147).
        NEW.item_id := 'USLB-SW-' || NEW.hazard::text || '-' ||
                       lpad(NEW.seq::text, 5, '0');
    ELSE
        NEW.item_id := 'USL-SW-' || NEW.hazard::text || '-' ||
                       COALESCE(NEW.primary_overlay::text, 'R00') || '-' ||
                       NEW.primary_technique::text || '-' ||
                       lpad(NEW.seq::text, 5, '0');
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

FORBID_APPROVED_MUTATION = """
CREATE OR REPLACE FUNCTION usalama_items_immutable_when_approved() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'approved' THEN
        RAISE EXCEPTION
            'item % is approved and immutable; author a new item that supersedes it',
            OLD.item_id
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

APPEND_ONLY = """
CREATE OR REPLACE FUNCTION usalama_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only; % is not permitted', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.execute(SET_ITEM_ID)
    op.execute(
        """
        CREATE TRIGGER items_set_item_id
        BEFORE INSERT OR UPDATE ON items
        FOR EACH ROW EXECUTE FUNCTION usalama_items_set_item_id();
        """
    )

    op.execute(FORBID_APPROVED_MUTATION)
    # Ordered after items_set_item_id alphabetically so the guard runs last and
    # reports the item's real identifier.
    op.execute(
        """
        CREATE TRIGGER zz_items_immutable_when_approved
        BEFORE UPDATE OR DELETE ON items
        FOR EACH ROW EXECUTE FUNCTION usalama_items_immutable_when_approved();
        """
    )

    op.execute(APPEND_ONLY)
    for table in ("audit_events", "item_reviews"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_append_only
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION usalama_append_only();
            """
        )

    # The sequence allocator must be atomic under concurrency; it relies on the
    # primary key for the ON CONFLICT target, which 0001 already created.
    op.execute(
        """
        COMMENT ON TABLE audit_events IS
        'Append-only. Enforced by trigger audit_events_append_only.';
        """
    )


def downgrade() -> None:
    for table in ("audit_events", "item_reviews"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table};")
    op.execute("DROP TRIGGER IF EXISTS zz_items_immutable_when_approved ON items;")
    op.execute("DROP TRIGGER IF EXISTS items_set_item_id ON items;")
    op.execute("DROP FUNCTION IF EXISTS usalama_append_only();")
    op.execute("DROP FUNCTION IF EXISTS usalama_items_immutable_when_approved();")
    op.execute("DROP FUNCTION IF EXISTS usalama_items_set_item_id();")
