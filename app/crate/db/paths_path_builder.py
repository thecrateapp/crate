"""Path-building helpers for Music Paths."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext

from crate.artist_coherence import CoherenceContext, PathCoherence
from crate.db.paths_candidates import _find_anchor_track, _find_best_candidate
from crate.db.paths_similarity import (
    _artist_affinity,
    _expand_genre_weights,
    _load_artist_genres,
    _load_artist_similarity_graph,
    _load_shared_members_graph,
    make_path_genre_overlap_scorer,
)
from crate.db.paths_vectors import _lerp
from crate.config import transition_fit_enabled
from crate.db.queries.artist_coherence import find_facet_neighbour_artists
from crate.db.queries.artist_facets import get_artist_facets_by_names
from crate.db.queries.recommendation_context import load_endpoint_contexts
from crate.db.tx import read_scope
from crate.recommendation_policy import path_artist_key
from crate.smart_mix.transition_fit import RowTransitionScorer
from crate.track_versions import track_song_identity


_NEIGHBOUR_LIMIT = 16
_NEIGHBOUR_SIDE_ANCHORS = 3


def _load_facet_rows(names: list[str], *, session=None) -> dict[str, list[dict]]:
    """Facet assignments of many artists, keyed by lowercase name, in one query."""
    return get_artist_facets_by_names(names, session=session) if names else {}


def _facet_neighbour_keys(
    anchors: list[str],
    exclude: list[str],
    *,
    limit: int = _NEIGHBOUR_LIMIT,
    session=None,
) -> list[str]:
    """Lowercase names of artists sharing scene, era, label or origin with the anchors."""
    if not anchors:
        return []
    found = find_facet_neighbour_artists(
        anchors, exclude_names=exclude, limit=limit, session=session
    )
    return [item["artist"].lower().strip() for item in found if item.get("artist")]


def _resolve_path_anchors(
    origin_type,
    origin_value,
    origin_vec,
    dest_type,
    dest_value,
    dest_vec,
    *,
    recent_song_keys=None,
    previous_song_keys=None,
    previous_track_ids=None,
    selection_seed=None,
    session=None,
):
    def find(kind, value, vector, other=None):
        excluded = {other["id"]} if other else set()
        key = track_song_identity(other) if other else None
        options: dict = {"exclude_song_keys": {key}} if key is not None else {}
        if kind != "track" and (
            recent_song_keys
            or previous_song_keys
            or previous_track_ids
            or selection_seed is not None
        ):
            options.update(
                recent_song_keys=recent_song_keys,
                previous_song_keys=previous_song_keys,
                previous_track_ids=previous_track_ids,
                selection_seed=f"{selection_seed}:{kind}:{value}"
                if selection_seed is not None
                else None,
            )
        return _find_anchor_track(
            kind, value, vector, excluded, session=session, **options
        )

    if dest_type == "track" and origin_type != "track":
        last = find(dest_type, dest_value, dest_vec)
        first = find(origin_type, origin_value, origin_vec, last)
    else:
        first = find(origin_type, origin_value, origin_vec)
        last = find(dest_type, dest_value, dest_vec, first)
        if (
            last is None
            and first is not None
            and origin_type != "track"
            and dest_type != "track"
        ):
            last = find(dest_type, dest_value, dest_vec)
            if last is not None:
                first = find(origin_type, origin_value, origin_vec, last)
    if (
        first
        and last
        and (key := track_song_identity(first)) is not None
        and key == track_song_identity(last)
    ):
        if dest_type == "track" and origin_type != "track":
            first = None
        else:
            last = None
    return first, last


def compute_path(
    origin_type: str,
    origin_value: str,
    origin_vec: list[float],
    dest_type: str,
    dest_value: str,
    dest_vec: list[float],
    step_count: int = 20,
    waypoint_vecs: list[list[float]] | None = None,
    *,
    endpoint_contexts: list[dict] | None = None,
    recent_song_keys: set[tuple[str, str]] | None = None,
    previous_song_keys: set[tuple[str, str]] | None = None,
    previous_track_ids: set[int] | None = None,
    selection_seed: str | None = None,
    diagnostics: dict | None = None,
    session=None,
) -> list[dict]:
    """Compute a music path through bliss vector space."""
    with nullcontext(session) if session is not None else read_scope() as current:
        sim_graph = _load_artist_similarity_graph(session=current)
        genre_map = _load_artist_genres(session=current)
        member_graph = _load_shared_members_graph(session=current)

        chain = [origin_vec]
        if waypoint_vecs:
            chain.extend(waypoint_vecs)
        chain.append(dest_vec)

        num_segments = len(chain) - 1
        inner_steps = max(0, step_count - 2)

        used_ids: set[int] = set()
        used_titles: set[str] = set()
        recent_artists: list[str] = []
        # Artists already on the path: later steps prefer someone new.
        used_artist_keys: set[str] = set()
        recent_tracks: list[dict] = []
        used_song_keys: set[tuple[str, str]] = set()

        contexts = endpoint_contexts
        if contexts is None:
            contexts = load_endpoint_contexts(
                [(origin_type, origin_value), (dest_type, dest_value)], session=current
            )
        segment_contexts = [
            contexts[index : index + 2] if len(contexts) == len(chain) else contexts
            for index in range(num_segments)
        ]
        genre_scorers = [
            make_path_genre_overlap_scorer(genre_map, values)
            for values in segment_contexts
        ]
        transition_scorer = (
            RowTransitionScorer(genre_map) if transition_fit_enabled() else None
        )
        coherence_context = CoherenceContext(
            genre_map=genre_map,
            facet_rows={},
            expand=_expand_genre_weights,
            facet_loader=lambda names: _load_facet_rows(names, session=current),
        )
        segment_coherence = [
            PathCoherence(
                coherence_context,
                origin=tuple(
                    artist
                    for artist in (values[0].get("artists") if values else None) or []
                    if artist
                ),
                destination=tuple(
                    artist
                    for artist in (values[-1].get("artists") if values else None) or []
                    if artist
                ),
            )
            for values in segment_contexts
        ]

        def make_entry(track: dict, step: int, progress: float) -> dict:
            title_key = f"{track['artist']}::{track['title']}"
            used_ids.add(track["id"])
            used_titles.add(title_key.lower())
            song_key = track_song_identity(track)
            if song_key is not None:
                used_song_keys.add(song_key)
            recent_tracks.append(track)
            del recent_tracks[:-5]
            recent_artists.append(track["artist"])
            used_artist_keys.add(path_artist_key(track))
            if len(recent_artists) > 3:
                recent_artists.pop(0)
            entity_uid = str(track["entity_uid"]) if track.get("entity_uid") else None
            return {
                "step": step,
                "progress": round(progress, 4),
                "track_id": track["id"],
                "entity_uid": entity_uid,
                "title": track["title"],
                "artist": track["artist"],
                "album_artist": track.get("album_artist"),
                "artist_entity_uid": track.get("artist_entity_uid"),
                "album": track.get("album"),
                "album_id": track.get("album_id"),
                "album_entity_uid": track.get("album_entity_uid"),
                "format": track.get("format"),
                "bitrate": track.get("bitrate"),
                "sample_rate": track.get("sample_rate"),
                "bit_depth": track.get("bit_depth"),
                "duration": track.get("duration"),
                "path": track.get("path"),
                "bpm": track.get("bpm"),
                "audio_key": track.get("audio_key"),
                "audio_scale": track.get("audio_scale"),
                "energy": track.get("energy"),
                "danceability": track.get("danceability"),
                "valence": track.get("valence"),
                "bliss_vector": list(track["bliss_vector"])
                if track.get("bliss_vector")
                else None,
                "distance": round(track["distance"], 6),
            }

        path_tracks: list[dict] = []
        first, last = _resolve_path_anchors(
            origin_type,
            origin_value,
            origin_vec,
            dest_type,
            dest_value,
            dest_vec,
            recent_song_keys=recent_song_keys,
            previous_song_keys=previous_song_keys,
            previous_track_ids=previous_track_ids,
            selection_seed=selection_seed,
            session=current,
        )
        if diagnostics is not None:
            diagnostics.update(
                {
                    "origin_track_id": first["id"] if first else None,
                    "destination_track_id": last["id"] if last else None,
                }
            )
        if first:
            path_tracks.append(make_entry(first, 0, 0.0))
            last_actual_vec = (
                list(first["bliss_vector"]) if first.get("bliss_vector") else origin_vec
            )
        else:
            last_actual_vec = origin_vec

        if last:
            used_artist_keys.add(path_artist_key(last))
            used_ids.add(last["id"])
            used_titles.add(f"{last['artist']}::{last['title']}".lower())
            song_key = track_song_identity(last)
            if song_key is not None:
                used_song_keys.add(song_key)

        neighbour_cache: dict[tuple[str, ...], list[str]] = {}

        def neighbours_of(anchors: Sequence[str]) -> list[str]:
            """Facet neighbours of some anchors, looked up once per anchor set."""
            key = tuple(dict.fromkeys(a.lower().strip() for a in anchors if a))
            if key and key not in neighbour_cache:
                # Room for the artists already on the path, which are dropped below.
                neighbour_cache[key] = _facet_neighbour_keys(
                    list(key),
                    [],
                    limit=_NEIGHBOUR_LIMIT + len(used_artist_keys),
                    session=current,
                )
            return neighbour_cache.get(key, [])

        def coherent_keys(side: Sequence[str]) -> list[str]:
            """Artists of the previous artist's context and the segment's far end."""
            merged = [
                *neighbours_of(recent_artists[-1:]),
                *neighbours_of(side[:_NEIGHBOUR_SIDE_ANCHORS]),
            ]
            return [key for key in dict.fromkeys(merged) if key not in used_artist_keys]

        for global_step in range(1, inner_steps + 1):
            global_progress = global_step / max(1, step_count - 1)
            position = global_progress * num_segments
            segment_index = min(int(position), num_segments - 1)
            local_progress = position - segment_index
            lerp_target = _lerp(
                chain[segment_index], chain[segment_index + 1], local_progress
            )
            search_target = _lerp(last_actual_vec, lerp_target, 0.55)
            target_artists = list(
                dict.fromkeys(
                    artist
                    for context in segment_contexts[segment_index]
                    for artist in context["artists"]
                )
            )
            coherence = segment_coherence[segment_index]
            coherence.progress = local_progress
            side = coherence.destination if local_progress >= 0.5 else coherence.origin
            track = _find_best_candidate(
                search_target,
                used_ids,
                used_titles,
                recent_artists,
                sim_graph,
                genre_map,
                member_graph,
                target_artists,
                artist_affinity=_artist_affinity,
                genre_overlap=genre_scorers[segment_index],
                recent_tracks=recent_tracks,
                exclude_song_keys=used_song_keys,
                recent_song_keys=recent_song_keys,
                previous_song_keys=previous_song_keys,
                previous_track_ids=previous_track_ids,
                selection_seed=f"{selection_seed}:{global_step}"
                if selection_seed is not None
                else None,
                transition_scorer=transition_scorer,
                coherence=coherence,
                exclude_artist_keys=used_artist_keys,
                coherent_artist_keys=lambda side=side: coherent_keys(side),
                session=current,
            )
            if track:
                path_tracks.append(make_entry(track, global_step, global_progress))
                last_actual_vec = (
                    list(track["bliss_vector"])
                    if track.get("bliss_vector")
                    else last_actual_vec
                )

        if last:
            path_tracks.append(make_entry(last, step_count - 1, 1.0))

        return path_tracks


__all__ = ["compute_path"]
