"""Initial Step 1 baseline revision (no business tables yet).

Establishes the PostgreSQL Alembic migration chain and alembic_version table.
Domain tables will be added starting in Step 2 (identity, tenancy, branches, etc.).

Revision ID: 0001_initial_foundation
Revises:
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001_initial_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Deliberately empty baseline revision: no premature or fake business schema.
    pass


def downgrade() -> None:
    pass
