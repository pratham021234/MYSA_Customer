"""ORM model registry imported by Alembic for migration metadata discovery.

Step 1 deliberately defines zero business tables to avoid premature or fabricated schemas.
As domain models are implemented (starting in Step 2), import them here so Alembic's
Base.metadata captures them automatically.
"""

from app.db.base import Base

__all__ = ["Base"]
