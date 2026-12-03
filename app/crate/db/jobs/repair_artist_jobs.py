from uuid import uuid4

from sqlalchemy import text

from crate.db.tx import transaction_scope


def find_artist_canonical(artist_name: str) -> dict | None:
    with transaction_scope() as session:
        row = (
            session.execute(
                text(
                    "SELECT name FROM library_artists WHERE LOWER(name) = LOWER(:artist) LIMIT 1"
                ),
                {"artist": artist_name},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


def update_artist_has_photo(artist_name: str, has_photo: int) -> None:
    with transaction_scope() as session:
        session.execute(
            text("UPDATE library_artists SET has_photo = :photo WHERE name = :name"),
            {"photo": has_photo, "name": artist_name},
        )


def rename_artist(old_name: str, new_name: str, folder_name: str) -> bool:
    """Rename an artist, returning whether the source merged into another row."""

    if not old_name:
        return False
    with transaction_scope() as session:
        existing = (
            session.execute(
                text("SELECT 1 FROM library_artists WHERE name = :name"),
                {"name": old_name},
            )
            .mappings()
            .first()
        )
        if not existing:
            return False

        if old_name == new_name:
            session.execute(
                text(
                    """
                    UPDATE library_artists
                    SET folder_name = COALESCE(NULLIF(:folder, ''), folder_name)
                    WHERE name = :name
                    """
                ),
                {"folder": folder_name, "name": old_name},
            )
            return False

        target = (
            session.execute(
                text("SELECT 1 FROM library_artists WHERE name = :name"),
                {"name": new_name},
            )
            .mappings()
            .first()
        )
        merged = target is not None
        temp_name = f"__crate_tmp__{uuid4().hex}"

        session.execute(
            text(
                """
                INSERT INTO library_artists (name, folder_name)
                VALUES (:name, :folder_name)
                """
            ),
            {"name": temp_name, "folder_name": folder_name or None},
        )
        session.execute(
            text(
                "UPDATE library_albums SET artist = :temp_name WHERE artist = :old_name"
            ),
            {"temp_name": temp_name, "old_name": old_name},
        )
        session.execute(
            text(
                "UPDATE artist_genres SET artist_name = :temp_name WHERE artist_name = :old_name"
            ),
            {"temp_name": temp_name, "old_name": old_name},
        )

        if target:
            session.execute(
                text(
                    """
                    UPDATE library_artists
                    SET folder_name = COALESCE(NULLIF(folder_name, ''), NULLIF(:folder, ''), folder_name)
                    WHERE name = :name
                    """
                ),
                {"folder": folder_name, "name": new_name},
            )
            session.execute(
                text(
                    """
                    INSERT INTO artist_genres (artist_name, genre_id, weight, source)
                    SELECT :new_name, genre_id, weight, source
                    FROM artist_genres
                    WHERE artist_name = :temp_name
                    ON CONFLICT (artist_name, genre_id) DO UPDATE
                    SET weight = GREATEST(artist_genres.weight, EXCLUDED.weight)
                    """
                ),
                {"new_name": new_name, "temp_name": temp_name},
            )
            session.execute(
                text("DELETE FROM artist_genres WHERE artist_name = :temp_name"),
                {"temp_name": temp_name},
            )
            session.execute(
                text(
                    "UPDATE library_albums SET artist = :new_name WHERE artist = :temp_name"
                ),
                {"new_name": new_name, "temp_name": temp_name},
            )
            session.execute(
                text("DELETE FROM library_artists WHERE name = :old_name"),
                {"old_name": old_name},
            )
        else:
            session.execute(
                text(
                    """
                    UPDATE library_artists
                    SET name = :new_name,
                        folder_name = COALESCE(NULLIF(:folder, ''), folder_name)
                    WHERE name = :old_name
                    """
                ),
                {"new_name": new_name, "folder": folder_name, "old_name": old_name},
            )
            session.execute(
                text(
                    "UPDATE library_albums SET artist = :new_name WHERE artist = :temp_name"
                ),
                {"new_name": new_name, "temp_name": temp_name},
            )
            session.execute(
                text(
                    "UPDATE artist_genres SET artist_name = :new_name WHERE artist_name = :temp_name"
                ),
                {"new_name": new_name, "temp_name": temp_name},
            )

        session.execute(
            text("DELETE FROM library_artists WHERE name = :temp_name"),
            {"temp_name": temp_name},
        )
        session.execute(
            text(
                "UPDATE library_tracks SET artist = :new_name WHERE artist = :old_name"
            ),
            {"new_name": new_name, "old_name": old_name},
        )
        return merged


def merge_artist_into_artist(
    source_artist_name: str,
    target_artist_name: str,
    old_path: str,
    new_path: str,
) -> None:
    if not source_artist_name or not target_artist_name:
        return
    with transaction_scope() as session:
        session.execute(
            text(
                """
                UPDATE library_albums
                SET artist = :target_artist,
                    path = REPLACE(path, :old_prefix, :new_prefix),
                    updated_at = NOW()
                WHERE artist = :source_artist
                  AND path LIKE :pattern
                """
            ),
            {
                "source_artist": source_artist_name,
                "target_artist": target_artist_name,
                "old_prefix": old_path + "/",
                "new_prefix": new_path + "/",
                "pattern": old_path + "/%",
            },
        )
        session.execute(
            text(
                """
                UPDATE library_tracks
                SET artist = :target_artist,
                    albumartist = :target_artist,
                    path = REPLACE(path, :old_prefix, :new_prefix),
                    updated_at = NOW()
                WHERE (artist = :source_artist OR albumartist = :source_artist)
                  AND path LIKE :pattern
                """
            ),
            {
                "source_artist": source_artist_name,
                "target_artist": target_artist_name,
                "old_prefix": old_path + "/",
                "new_prefix": new_path + "/",
                "pattern": old_path + "/%",
            },
        )
        session.execute(
            text(
                """
                INSERT INTO artist_genres (artist_name, genre_id, weight, source)
                SELECT :target_artist, genre_id, weight, source
                FROM artist_genres
                WHERE artist_name = :source_artist
                ON CONFLICT (artist_name, genre_id) DO UPDATE
                SET weight = GREATEST(artist_genres.weight, EXCLUDED.weight)
                """
            ),
            {
                "source_artist": source_artist_name,
                "target_artist": target_artist_name,
            },
        )
        session.execute(
            text("DELETE FROM artist_genres WHERE artist_name = :source_artist"),
            {"source_artist": source_artist_name},
        )
        session.execute(
            text("""
                INSERT INTO library_artist_facets
                    (artist_id, dimension, slug, name, confidence, rationale,
                     provenance, provenance_model, updated_at)
                SELECT target.id, facet.dimension, facet.slug, facet.name,
                       facet.confidence, facet.rationale, facet.provenance,
                       facet.provenance_model, NOW()
                FROM library_artist_facets facet
                JOIN library_artists source ON source.id = facet.artist_id
                JOIN library_artists target ON target.name = :target_artist
                WHERE source.name = :source_artist
                ON CONFLICT (artist_id, dimension, slug) DO UPDATE
                SET confidence = CASE
                        WHEN library_artist_facets.confidence = 'high'
                          OR EXCLUDED.confidence = 'high' THEN 'high'
                        WHEN library_artist_facets.confidence = 'medium'
                          OR EXCLUDED.confidence = 'medium' THEN 'medium'
                        ELSE 'low'
                    END,
                    rationale = COALESCE(
                        NULLIF(library_artist_facets.rationale, ''), EXCLUDED.rationale
                    ),
                    provenance = CASE
                        WHEN library_artist_facets.provenance = 'legacy'
                        THEN EXCLUDED.provenance
                        ELSE library_artist_facets.provenance
                    END,
                    provenance_model = COALESCE(
                        library_artist_facets.provenance_model,
                        EXCLUDED.provenance_model
                    ),
                    updated_at = NOW()
            """),
            {
                "source_artist": source_artist_name,
                "target_artist": target_artist_name,
            },
        )
        session.execute(
            text("DELETE FROM library_artists WHERE name = :source_artist"),
            {"source_artist": source_artist_name},
        )
        session.execute(
            text(
                """
                UPDATE library_artists
                SET updated_at = NOW()
                WHERE name = :target_artist
                """
            ),
            {"target_artist": target_artist_name},
        )


def find_canonical_artist_by_folder(folder_name: str) -> dict | None:
    with transaction_scope() as session:
        row = (
            session.execute(
                text(
                    "SELECT name FROM library_artists "
                    "WHERE folder_name = :folder OR LOWER(name) = LOWER(:name) LIMIT 1"
                ),
                {"folder": folder_name, "name": folder_name},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


def count_artist_tracks(artist_name: str) -> int:
    with transaction_scope() as session:
        row = (
            session.execute(
                text(
                    "SELECT COUNT(*) AS c FROM library_tracks t "
                    "JOIN library_albums a ON t.album_id = a.id WHERE a.artist = :artist"
                ),
                {"artist": artist_name},
            )
            .mappings()
            .first()
        )
    return int(row["c"]) if row else 0


__all__ = [
    "count_artist_tracks",
    "find_artist_canonical",
    "find_canonical_artist_by_folder",
    "merge_artist_into_artist",
    "rename_artist",
    "update_artist_has_photo",
]
