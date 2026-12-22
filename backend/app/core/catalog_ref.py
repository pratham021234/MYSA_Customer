"""Deterministic, opaque catalog reference tokens scoped to a published menu version.

Avoids exposing raw internal PostgreSQL UUIDs on public customer endpoints while
providing unambiguous 1-to-1 lookup back into the frozen `menu_versions.snapshot`.
"""

from __future__ import annotations

import hashlib
import uuid


def catalog_ref(version_id: uuid.UUID, kind: str, entity_id: str) -> str:
    digest = hashlib.sha256(f"mysa:cat:{version_id}:{kind}:{entity_id}".encode()).hexdigest()
    return f"{kind[0]}{digest[:15]}"
