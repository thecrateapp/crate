from __future__ import annotations

import ast
from pathlib import Path


FEDERATION_API_PATH = Path(__file__).resolve().parents[1] / "crate/api/federation.py"


def test_signed_request_verification_is_offloaded_from_the_event_loop() -> None:
    source = FEDERATION_API_PATH.read_text()

    assert "await asyncio.to_thread(_verify_signed_node_request" in source


def test_async_federation_routes_do_not_call_blocking_services_directly() -> None:
    source = FEDERATION_API_PATH.read_text()
    tree = ast.parse(source)
    blocking_names = {
        "_catalog_manifest_items",
        "_catalog_manifest_items_after",
        "_catalog_manifest_snapshot",
        "_catalog_summary_descriptor",
        "_catalog_summary_for_peer",
        "_snapshot_manifest_for_peer",
        "_snapshot_block_lookup",
        "get_catalog_snapshot",
        "get_ready_catalog_snapshot",
        "create_task_dedup",
        "get_catalog_summary",
        "list_catalog_summary_heads",
        "peer_search_policy",
        "catalog_share_policy",
        "_federated_artist_sidecar_image",
        "_peer_has_capability",
        "_public_album_detail",
        "_public_artist_detail",
        "_public_facet_payload",
        "_public_track_detail",
        "_request_redis",
        "_require_capability",
        "_require_user_assertion",
        "_serve_federated_album_asset",
        "_serve_federated_asset",
        "acquire_prepare_reservation",
        "acquire_stream_slot",
        "append_domain_event",
        "catalog_high_water_mark",
        "catalog_retention_floor",
        "create_ticket",
        "get_ticket",
        "get_track_delivery_row_by_entity_uid",
        "handle_remote_search",
        "inspect_playback_preparation",
        "list_catalog_changes",
        "prepare_playback",
        "reconcile_stream_bytes",
        "record_playback_prepare_request",
        "record_playback_prepare_result",
        "record_remote_playback_delivery",
        "release_stream_slot",
        "reserve_stream_bytes",
        "resolve_playback",
        "taxonomy_release_health",
        "validate_ticket",
    }
    blocking_attributes = {
        "repo.get_local_node",
        "repo.get_remote_subject",
        "repo.record_audit_event",
        "repo.update_peer",
        "trust_repo.get_active_local_key",
        "trust_repo.get_peer_verification_key",
        "trust_repo.list_peer_public_keys",
        "trust_repo.upsert_peer_key",
    }
    violations: list[str] = []

    for function in ast.walk(tree):
        if not isinstance(function, ast.AsyncFunctionDef):
            continue
        for call in ast.walk(function):
            if not isinstance(call, ast.Call):
                continue
            name = ast.unparse(call.func)
            if name in blocking_names or name in blocking_attributes:
                violations.append(f"{function.name}:{call.lineno}:{name}")

    assert violations == []


SEARCH_STREAM_PATH = (
    Path(__file__).resolve().parents[1] / "crate/federation/search_stream.py"
)


def test_federated_search_stream_offloads_its_database_reads() -> None:
    """The SSE generator runs on the event loop; every DB read goes to a thread."""
    tree = ast.parse(SEARCH_STREAM_PATH.read_text())
    blocking_names = {
        "_load_album_counts",
        "_load_context",
        "_load_summaries",
        "_replica_peers",
        "_replica_ready_node_uids",
        "_replica_results",
        "_routing_decision",
        "_search_source_index",
        "_stale_replica_node_uids",
        "album_counts",
        "load_context",
        "local_album_counts",
        "local_search",
        "replica_ready",
        "replica_ready_node_uids",
        "search",
        "search_replicas",
        "search_source_index",
        "stale_lookup",
        "stale_node_uids",
        "summaries",
    }
    violations = [
        f"{function.name}:{call.lineno}:{ast.unparse(call.func)}"
        for function in ast.walk(tree)
        if isinstance(function, ast.AsyncFunctionDef)
        for call in ast.walk(function)
        if isinstance(call, ast.Call) and ast.unparse(call.func) in blocking_names
    ]

    assert violations == []
