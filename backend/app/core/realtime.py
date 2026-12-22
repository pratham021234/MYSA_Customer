"""Redis Pub/Sub real-time notification bus (PostgreSQL remains sole source of truth).

Design guarantees:
- Events carry minimal non-sensitive change notifications (no guest cookies, secrets,
  staff-only notes, or internal customer data).
- Publishing is best-effort: if Redis is unavailable, PostgreSQL transactions are NEVER
  rolled back or corrupted — we log a warning and return `delivered=False`.
- Clients subscribe via authenticated SSE endpoints (`staff` or `guest_session`) and
  always recover missed events by refetching authoritative PostgreSQL state via REST.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.db.redis import RedisManager

logger = logging.getLogger("mysa.realtime")


def staff_branch_channel(org_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    return f"mysa:rt:org:{org_id}:branch:{branch_id}:staff"


def station_channel(org_id: uuid.UUID, branch_id: uuid.UUID, station_id: uuid.UUID) -> str:
    return f"mysa:rt:org:{org_id}:branch:{branch_id}:station:{station_id}"


def guest_session_channel(guest_session_id: uuid.UUID) -> str:
    return f"mysa:rt:guest:{guest_session_id}"


class RealtimePublisher:
    """Best-effort Redis Pub/Sub publisher for staff, KDS, and guest SSE streams."""

    def __init__(self, redis_manager: RedisManager) -> None:
        self._redis = redis_manager

    def publish(self, channel: str, *, event_type: str, payload: dict[str, Any]) -> bool:
        client = self._redis.client
        if client is None:
            return False
        message = json.dumps(
            {
                "event": event_type,
                "timestamp": datetime.now(UTC).isoformat(),
                "data": payload,
            }
        )
        try:
            client.publish(channel, message)
            return True
        except RedisError as exc:
            logger.warning(
                "Realtime publish failed for channel=%s (%s); DB state unaffected.",
                channel,
                exc.__class__.__name__,
            )
            return False


async def sse_event_generator(
    *,
    settings: Settings,
    channels: list[str],
    heartbeat_seconds: float = 15.0,
) -> AsyncGenerator[str, None]:
    """Stream Redis Pub/Sub notifications as Server-Sent Events with keepalive heartbeats."""
    yield f"event: connected\ndata: {json.dumps({'ok': True})}\n\n"

    if settings.REDIS_URL is None:
        # Honest fallback: keep connection alive with periodic heartbeat; client polls REST.
        while True:
            await asyncio.sleep(heartbeat_seconds)
            yield ": heartbeat-no-redis\n\n"

    sub_client: redis.Redis[str] | None = None
    pubsub = None
    try:
        sub_client = redis.Redis.from_url(
            settings.REDIS_URL.get_secret_value(),
            decode_responses=True,
            socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=2.0,
        )
        pubsub = sub_client.pubsub(ignore_subscribe_messages=True)
        pubsub.subscribe(*channels)

        elapsed = 0.0
        while True:
            try:
                msg = await asyncio.to_thread(pubsub.get_message, timeout=1.0)
            except RedisError:
                yield ": redis-unavailable\n\n"
                await asyncio.sleep(heartbeat_seconds)
                continue

            if msg and msg.get("type") == "message" and isinstance(msg.get("data"), str):
                yield f"event: update\ndata: {msg['data']}\n\n"
                elapsed = 0.0
            else:
                elapsed += 1.0
                if elapsed >= heartbeat_seconds:
                    yield ": heartbeat\n\n"
                    elapsed = 0.0
    except asyncio.CancelledError:
        return
    except RedisError:
        yield ": redis-disconnected\n\n"
    finally:
        if pubsub is not None:
            with contextlib.suppress(Exception):
                pubsub.close()
        if sub_client is not None:
            with contextlib.suppress(Exception):
                sub_client.close()
