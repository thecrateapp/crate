"""Canonical snapshot-backed admin operational surface."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.responses import StreamingResponse

from crate.api._deps import json_dumps
from crate.api.openapi_responses import AUTH_ERROR_RESPONSES
from crate.api.permissions import require_any_permission
from crate.api.redis_sse import close_pubsub, open_pubsub
from crate.api.schemas.operations import AdminOpsSnapshotResponse, ProblemSilenceRequest
from crate.db.ops_runtime import get_ops_runtime_state
from crate.db.ops_snapshot import get_cached_ops_snapshot
from crate.db.repositories.ops_overview_state import SYSTEM_OVERVIEW_KEY
from crate.db.repositories.ops_problem_silences import (
    delete_problem_silences,
    upsert_problem_silence,
)
from crate.db.snapshot_events import snapshot_channel
from crate.ops_overview.service import reapply_silences

router = APIRouter(tags=["admin"])

_OPS_SNAPSHOT_CAPABILITIES = (
    "ops.health.view",
    "ops.logs.view",
    "ops.tasks.manage",
    "ops.runtime.manage",
)


def _require_ops_snapshot_viewer(request: Request) -> dict:
    return require_any_permission(request, _OPS_SNAPSHOT_CAPABILITIES)


@router.get(
    "/api/admin/ops-snapshot",
    response_model=AdminOpsSnapshotResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get the canonical admin operational snapshot",
)
def api_admin_ops_snapshot(request: Request, fresh: bool = False):
    _require_ops_snapshot_viewer(request)
    return get_cached_ops_snapshot(fresh=fresh)


async def _ops_stream() -> AsyncIterator[str]:
    yield f"data: {json_dumps(get_cached_ops_snapshot())}\n\n"
    pubsub = None
    channel = snapshot_channel("ops", "dashboard")
    try:
        pubsub = await open_pubsub(channel)
        heartbeat_counter = 0
        while True:
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=1.0
            )
            if message and message.get("type") == "message":
                yield f"data: {json_dumps(get_cached_ops_snapshot())}\n\n"
                heartbeat_counter = 0
                continue
            heartbeat_counter += 1
            if heartbeat_counter >= 30:
                heartbeat_counter = 0
                yield ": heartbeat\n\n"
    except Exception:
        while True:
            yield f"data: {json_dumps(get_cached_ops_snapshot())}\n\n"
            await asyncio.sleep(15)
    finally:
        if pubsub is not None:
            await close_pubsub(pubsub, channel)


@router.get(
    "/api/admin/ops-stream",
    responses=AUTH_ERROR_RESPONSES,
    summary="Stream admin operational snapshot updates",
)
async def api_admin_ops_stream(request: Request):
    _require_ops_snapshot_viewer(request)
    return StreamingResponse(
        _ops_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_SILENCE_DURATIONS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "until_change": None,
}


@router.post(
    "/api/admin/ops/problems/{key:path}/silence",
    status_code=204,
    responses=AUTH_ERROR_RESPONSES,
    summary="Silence a known overview problem",
)
def api_admin_ops_silence_problem(
    key: str, body: ProblemSilenceRequest, request: Request
):
    user = require_any_permission(request, ("ops.runtime.manage",))
    stored = get_ops_runtime_state(SYSTEM_OVERVIEW_KEY) or {}
    problem = next(
        (p for p in stored.get("problems") or [] if p.get("key") == key), None
    )
    if problem is None:
        raise HTTPException(status_code=404, detail="Unknown problem")
    now = datetime.now(timezone.utc)
    delta = _SILENCE_DURATIONS[body.duration]
    upsert_problem_silence(
        key,
        silenced_severity=problem["severity"],
        until=now + delta if delta is not None else None,
        created_by=user["id"],
    )
    reapply_silences(now)
    return Response(status_code=204)


@router.delete(
    "/api/admin/ops/problems/{key:path}/silence",
    status_code=204,
    responses=AUTH_ERROR_RESPONSES,
    summary="Remove the silence of an overview problem",
)
def api_admin_ops_unsilence_problem(key: str, request: Request):
    """Remove the silence of an overview problem.

    Idempotent: deleting an unknown key, or one that is not silenced, is also a 204,
    so a repeated or racing unsilence never fails.
    """
    require_any_permission(request, ("ops.runtime.manage",))
    delete_problem_silences([key])
    reapply_silences(datetime.now(timezone.utc))
    return Response(status_code=204)
