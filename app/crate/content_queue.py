"""Dramatiq lane for long new-content processing.

``process_new_content`` organises folders, enriches the artist and asks
MusicBrainz for every album; one run can hold a process for an hour or more.
On ``default`` it starved short user-initiated work (downloads, artwork
variants) once every default process was busy with it. crate-worker consumes
``content`` in pools of its own, sized by the variable below, so ``default``
keeps its processes. Tasks on this lane write to ``/music``: only rw workers
may consume it.
"""

from __future__ import annotations

import os

CONTENT_QUEUE = "content"

CONTENT_WORKER_PROCESSES_ENV = "CRATE_CONTENT_WORKER_PROCESSES"
DEFAULT_CONTENT_WORKER_PROCESSES = 1
_MAX_CONTENT_WORKER_PROCESSES = 8


def content_processes() -> int:
    """Single-thread pools for the content lane, bounded to 1..8."""
    try:
        value = int(
            os.environ.get(
                CONTENT_WORKER_PROCESSES_ENV, str(DEFAULT_CONTENT_WORKER_PROCESSES)
            )
        )
    except (TypeError, ValueError):
        return DEFAULT_CONTENT_WORKER_PROCESSES
    return max(1, min(_MAX_CONTENT_WORKER_PROCESSES, value))
