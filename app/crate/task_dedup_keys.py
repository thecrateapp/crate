"""Stable deduplication identities shared across task entrypoints."""

GLOBAL_CATALOG_FULL_DEDUP_KEY = "global-catalog:full"

# One registry mirror sync at a time, whoever asks (the refresh after a new
# catalog version, or the admin's "Sync now").
CATALOG_REGISTRY_SYNC_DEDUP_KEY = "catalog-registry:sync"

# analyze_playlist_stems runs one at a time: a wake-up (a Smart Mix playlist turned on,
# tracks added, the backfill yielding) shares the scheduler's key.
SMART_MIX_STEMS_DEDUP_KEY = "schedule:analyze_playlist_stems"
