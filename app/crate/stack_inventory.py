"""Host, deployment and service inventory for the Admin Stack map."""

from __future__ import annotations

import logging
import os
import re
import socket
from collections.abc import Callable
from datetime import UTC, datetime

from crate import docker_ctl

LOGGER = logging.getLogger(__name__)

INVENTORY_SCHEMA = 1
BRAIN_SERVICE = "crate-brain"
# The activator publishes monthly; past this a catalog is late, not just old.
STALE_CATALOG_DAYS = 45
_VERSION_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:-\d+)?$")
OBSERVABILITY_SERVICES = frozenset(
    {
        "crate-prometheus",
        "crate-grafana",
        "crate-node-exporter",
        "crate-cadvisor",
        "crate-postgres-exporter",
        "crate-redis-exporter",
        "crate-redis-durable-exporter",
        "crate-observability-docker-proxy",
    }
)
ACTION_PREFIXES = ("librarian-", "tidalrr", "slskd", "soulsync", "traefik", "nginx")
ACTIONS = ["restart", "stop", "start"]


def observability_project() -> str:
    return os.environ.get("CRATE_OBSERVABILITY_PROJECT", "").strip() or (
        "crate-observability"
    )


def host_identity() -> dict[str, str]:
    host_id = (
        os.environ.get("CRATE_HOST_ID", "").strip()
        or docker_ctl.daemon_name()
        or socket.gethostname()
    )
    return {
        "id": host_id,
        "name": os.environ.get("CRATE_HOST_NAME", "").strip() or host_id,
    }


def links() -> dict[str, str | None]:
    grafana = os.environ.get("CRATE_GRAFANA_URL", "").strip().rstrip("/")
    return {"grafana": grafana or None}


def actions_for(name: str, project: str, application: str) -> list[str]:
    """The unchanged prefix allowlist, limited to containers of this deployment."""
    if project != application or not name.startswith(ACTION_PREFIXES):
        return []
    return list(ACTIONS)


def build_inventory() -> dict:
    """Fail closed: Docker errors raise instead of returning an empty inventory."""
    application = docker_ctl.application_project()
    observability = observability_project()
    containers = docker_ctl.list_compose_containers([application, observability])
    services = []
    for container in containers:
        service = container["service"] or container["name"]
        observed = (
            container["project"] == observability or service in OBSERVABILITY_SERVICES
        )
        services.append(
            {
                "id": f"{container['project']}/{service}",
                "stack_id": "observability" if observed else "application",
                "service": service,
                "project": container["project"],
                "container_id": container["id"],
                "container_name": container["name"],
                "image": container["image"],
                "runtime_state": container["state"],
                "health": container["health"],
                "status": container["status"],
                "actions": actions_for(
                    container["name"], container["project"], application
                ),
            }
        )
    return {
        "schema_version": INVENTORY_SCHEMA,
        "availability": "available",
        "reason": None,
        "host": host_identity(),
        "stacks": [
            {"id": "application", "kind": "application", "project": application},
            {
                "id": "observability",
                "kind": "observability",
                "project": observability,
            },
        ],
        "services": services,
        "links": links(),
    }


def _catalog_age_days(version: str | None, now: datetime) -> int | None:
    """Days since the date a catalog version carries; ``None`` if it carries none."""
    found = _VERSION_DATE.match(version or "")
    if found is None:
        return None
    try:
        published = datetime.strptime(found.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None
    return max((now.date() - published).days, 0)


def _brain_fact_rows(facts: dict, now: datetime) -> list[dict[str, str]]:
    def fact(label: str, value: str, warning: bool = False) -> dict[str, str]:
        return {
            "label": label,
            "value": value,
            "tone": "warning" if warning else "neutral",
        }

    rows = []
    version = facts.get("catalog_version")
    age = _catalog_age_days(version, now)
    stale = age is not None and age > STALE_CATALOG_DAYS
    if version:
        rows.append(fact("Catalog version", version, stale))
    if age is not None:
        rows.append(fact("Catalog age", f"{age} day{'' if age == 1 else 's'}", stale))
    checked_at = facts.get("last_checked_at")
    if checked_at is not None:
        stamp = checked_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        rows.append(fact("Last sweep", stamp))
    by_status = facts.get("by_status") or {}
    rows.append(fact("Pending", str(by_status.get("pending", 0))))
    errors = int(by_status.get("error", 0))
    rows.append(fact("Errors", str(errors), errors > 0))
    return rows


def attach_brain_facts(
    inventory: dict,
    load_facts: Callable[[], dict | None],
    *,
    now: datetime | None = None,
) -> None:
    """Add the stored catalog state to the ``crate-brain`` service, if it is deployed.

    The facts come from what Crate stored after its last sweep, never from a call
    to the service, and a state that cannot be read leaves the inventory as it was.
    """
    targets = [
        service
        for service in inventory.get("services", [])
        if service["service"] == BRAIN_SERVICE
    ]
    if not targets:
        return
    try:
        facts = load_facts()
    except Exception:
        LOGGER.warning("cannot read the %s catalog state", BRAIN_SERVICE, exc_info=True)
        return
    if facts is None:
        return
    rows = _brain_fact_rows(facts, now or datetime.now(UTC))
    for service in targets:
        service["facts"] = [dict(row) for row in rows]


def unavailable_inventory(reason: str) -> dict:
    return {
        "schema_version": INVENTORY_SCHEMA,
        "availability": "unavailable",
        "reason": reason,
        "host": host_identity(),
        "stacks": [],
        "services": [],
        "links": links(),
    }


__all__ = [
    "ACTIONS",
    "OBSERVABILITY_SERVICES",
    "actions_for",
    "attach_brain_facts",
    "build_inventory",
    "host_identity",
    "observability_project",
    "unavailable_inventory",
]
