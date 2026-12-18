package catalog

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
)

func TestArtistTopTracksBySlugPreservesLookupErrors(t *testing.T) {
	tests := []struct {
		name string
		err  error
	}{
		{name: "artist missing", err: ErrNotFound},
		{name: "database unavailable", err: errors.New("database unavailable")},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			store := &Store{
				artistRowFn: func(context.Context, string, ...any) (map[string]any, error) {
					return nil, tt.err
				},
			}

			tracks, err := store.ArtistTopTracksBySlug(context.Background(), "remote-artist", 20)

			assert.Nil(t, tracks)
			assert.ErrorIs(t, err, tt.err)
		})
	}
}

func TestFavoritesScopesRowsToAuthenticatedUser(t *testing.T) {
	var receivedUserID int64
	store := &Store{
		favoritesFn: func(_ context.Context, userID int64) (map[string]any, error) {
			receivedUserID = userID
			return map[string]any{"items": []any{}}, nil
		},
	}

	payload, err := store.Favorites(context.Background(), 42)

	assert.NoError(t, err)
	assert.Equal(t, int64(42), receivedUserID)
	assert.Equal(t, map[string]any{"items": []any{}}, payload)
}

func TestTrackInfoUsesAuthenticatedUsersRating(t *testing.T) {
	var receivedUserID int64
	store := &Store{
		trackInfoFn: func(_ context.Context, userID int64, predicate string, identity any) (map[string]any, error) {
			receivedUserID = userID
			assert.Equal(t, "t.id = $2", predicate)
			assert.Equal(t, int64(17), identity)
			return map[string]any{"rating": int64(4)}, nil
		},
	}

	payload, err := store.TrackInfoByID(context.Background(), 42, 17)

	assert.NoError(t, err)
	assert.Equal(t, int64(42), receivedUserID)
	assert.Equal(t, int64(4), payload["rating"])
}

func TestBuildLocalFTSQuery(t *testing.T) {
	tests := []struct {
		name  string
		query string
		want  string
	}{
		{name: "single token", query: "High", want: "high:*"},
		{name: "multiple tokens", query: "High Vis", want: "high & vis:*"},
		{name: "punctuation", query: "Björk & París!", want: "björk & parís:*"},
		{name: "empty", query: "---", want: ""},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			assert.Equal(t, tt.want, buildLocalFTSQuery(tt.query))
		})
	}
}

func TestLocalSearchQueriesBoundCandidatesBeforeRanking(t *testing.T) {
	queries := []string{localArtistSearchSQL, localAlbumSearchSQL, localTrackSearchSQL}
	for _, query := range queries {
		assert.Contains(t, query, "fts_candidates AS")
		assert.Contains(t, query, "substring_candidates AS")
		assert.Equal(t, 2, strings.Count(query, "LIMIT $4"))
		assert.NotContains(t, query, "SELECT *")
	}
	assert.Contains(t, localTrackSearchSQL, "t.album ILIKE $2")
	assert.NotContains(t, localTrackSearchSQL, "a.name ILIKE $2")
}

func TestMain(m *testing.M) {
	LoadDefaultTaxonomy()
	os.Exit(m.Run())
}

func TestPublicAlbumSlug(t *testing.T) {
	got := publicAlbumSlug("2024 - High Vis - Guided Tour", "high-vis")
	assert.Equal(t, "guided-tour", got)
}

func TestSlugify(t *testing.T) {
	tests := []struct {
		name  string
		value string
		want  string
	}{
		{name: "punctuation", value: "  Live in Orlando, FL 3/14/2022  ", want: "live-in-orlando-fl-3-14-2022"},
		{name: "unicode accents", value: "Björk à París", want: "bjork-a-paris"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			assert.Equal(t, tt.want, slugify(tt.value))
		})
	}
}

func TestLooksLikeUUID(t *testing.T) {
	assert.True(t, looksLikeUUID("123e4567-e89b-12d3-a456-426614174000"), "expected valid uuid")
	assert.False(t, looksLikeUUID("123e4567e89b12d3a456426614174000"), "accepted compact uuid")
}

func TestNormalizeFloatSlice(t *testing.T) {
	values := normalizeFloatSlice([]any{1, float64(2.5), "3"})
	assert.Equal(t, []float64{1, 2.5, 3}, values)
}

func TestDeriveBlissSignature(t *testing.T) {
	signature := deriveBlissSignature([]any{0.1, 0.2, 0.4, 0.8})
	assert.NotNil(t, signature)
	for _, key := range []string{"texture", "motion", "density"} {
		value, ok := signature[key].(float64)
		assert.True(t, ok, "%s = %#v", key, signature[key])
		assert.Greater(t, value, float64(0))
	}
}

func TestSerializeEQFeatures(t *testing.T) {
	payload := serializeEQFeatures(map[string]any{
		"energy":              0.8,
		"loudness":            -8.5,
		"dynamic_range":       11.2,
		"spectral_complexity": 0.7,
		"danceability":        0.4,
		"valence":             0.3,
		"acousticness":        0.2,
		"instrumentalness":    0.1,
	})
	assert.Equal(t, 11.2, payload["dynamicRange"])
	assert.Equal(t, 0.7, payload["brightness"])
}

func TestEmptyTrackGenrePayload(t *testing.T) {
	payload := emptyTrackGenrePayload()
	for _, key := range []string{"primary", "topLevel", "source", "preset"} {
		_, ok := payload[key]
		assert.True(t, ok, "missing %s", key)
		assert.Nil(t, payload[key], "%s = %#v", key, payload[key])
	}
}

func TestUserLibraryCountsQueryKeepsCanonicalAndUnresolvedLegacyRefs(t *testing.T) {
	tests := []struct {
		name  string
		table string
	}{
		{name: "followed artists", table: "user_global_artist_follows"},
		{name: "saved albums", table: "user_global_album_saves"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			assert.Contains(t, userLibraryCountsQuery, tt.table)
		})
	}
	for _, table := range []string{"user_follows", "user_saved_albums"} {
		assert.Contains(t, userLibraryCountsQuery, table)
	}
	assert.Contains(t, userLibraryCountsQuery, "FROM crates c")
	assert.Contains(t, userLibraryCountsQuery, "AS crates")
	assert.Contains(t, userLibraryCountsQuery, "projected.user_id IS NULL")
}

func TestReadplaneUserLibraryQueriesUseCanonicalRefs(t *testing.T) {
	queries := []string{followedArtistsQuery, savedAlbumsQuery, followingArtistNameQuery}
	for _, query := range queries {
		assert.Contains(t, query, "user_global_")
		assert.Contains(t, query, "global_catalog_")
	}
}

func TestAnnotateGenreSummary(t *testing.T) {
	t.Run("mapped genre", func(t *testing.T) {
		row := map[string]any{
			"canonical_slug":        "post-hardcore",
			"canonical_name":        "post-hardcore",
			"canonical_description": "hardcore expanded into dynamics.",
			"top_level_slug":        "punk",
			"top_level_name":        "punk",
			"top_level_description": "fast and direct.",
			"canonical_eq_gains":    []float64{1, 2, 3},
			"preset_gains":          []float64{4, 5, 6},
			"preset_source":         "inherited",
			"preset_slug":           "punk",
			"preset_name":           "punk",
			"external_description":  "",
			"musicbrainz_mbid":      nil,
			"wikidata_entity_id":    nil,
			"wikidata_url":          nil,
		}

		annotateGenreSummary(row, true)

		assert.Equal(t, true, row["mapped"])
		assert.Equal(t, "hardcore expanded into dynamics.", row["description"])
		assert.Equal(t, 0, row["track_count"])
		_, ok := row["canonical_eq_gains"]
		assert.False(t, ok, "leaked canonical_eq_gains")
		preset, ok := row["eq_preset_resolved"].(map[string]any)
		assert.True(t, ok, "preset = %#v", row["eq_preset_resolved"])
		assert.Equal(t, "punk", preset["slug"])
	})

	t.Run("uses static top level when DB has self-reference", func(t *testing.T) {
		row := map[string]any{
			"canonical_slug":        "hardcore-punk",
			"canonical_name":        "hardcore punk",
			"canonical_description": "hardcore description",
			"top_level_slug":        "hardcore-punk",
			"top_level_name":        "hardcore punk",
			"top_level_description": "hardcore description",
		}

		annotateGenreSummary(row, false)

		assert.Equal(t, "punk", row["top_level_slug"])
		assert.Equal(t, genreTopLevelMetadata["punk"]["description"], row["top_level_description"])
	})

	t.Run("unmapped clears taxonomy fields", func(t *testing.T) {
		row := map[string]any{
			"canonical_slug":              nil,
			"top_level_slug":              "rock",
			"description":                 "old",
			"external_description":        "old",
			"external_description_source": "old",
			"musicbrainz_mbid":            "mbid",
			"wikidata_entity_id":          "qid",
			"wikidata_url":                "url",
		}

		annotateGenreSummary(row, false)

		assert.Equal(t, false, row["mapped"])
		for _, key := range []string{"top_level_slug", "description", "external_description", "musicbrainz_mbid"} {
			assert.Nil(t, row[key], "%s = %#v", key, row[key])
		}
	})
}

func TestLikedTracksStatementReadsGlobalLikes(t *testing.T) {
	statement := likedTracksStatement()

	for _, fragment := range []string{
		"FROM user_global_track_likes liked",
		"JOIN global_catalog_tracks track",
		"LEFT JOIN LATERAL",
		"FROM global_catalog_sources source",
		"FROM user_liked_tracks legacy",
		"projected.user_id IS NULL",
		"UNION ALL",
		"global_track_uid",
		"availability_json",
		"track.has_local",
		"track.has_remote",
		"ORDER BY liked_at DESC",
		"LIMIT $2",
	} {
		assert.Contains(t, statement, fragment)
	}
	// Remote-only likes have no local track: the canonical branch must keep
	// them with a LEFT JOIN rather than dropping them on library_tracks.
	assert.Contains(t, statement, "LEFT JOIN library_tracks local_track")
	assert.NotContains(t, statement, "JOIN library_tracks lt ON lt.id = ult.track_id")
	// FED4b: user references stay listed whatever the peer's state, so the
	// statement must not filter on peer visibility.
	assert.NotContains(t, strings.ToLower(statement), "hidden")
}

func TestLikedTracksAvailabilityMatchesFastAPI(t *testing.T) {
	tests := []struct {
		name         string
		hasLocal     any
		hasRemote    any
		availability any
		want         map[string]any
	}{
		{
			name:         "remote-only like",
			hasLocal:     false,
			hasRemote:    true,
			availability: map[string]any{},
			want:         map[string]any{"catalog": true, "stream": true, "import": true, "local": false, "remote": true},
		},
		{
			name:         "local-only like",
			hasLocal:     true,
			hasRemote:    false,
			availability: map[string]any{},
			want:         map[string]any{"catalog": true, "stream": true, "import": false, "local": true, "remote": false},
		},
		{
			name:         "local and remote",
			hasLocal:     true,
			hasRemote:    true,
			availability: map[string]any{},
			want:         map[string]any{"catalog": true, "stream": true, "import": true, "local": true, "remote": true},
		},
		{
			name:         "neither source",
			hasLocal:     false,
			hasRemote:    false,
			availability: map[string]any{},
			want:         map[string]any{"catalog": false, "stream": false, "import": false, "local": false, "remote": false},
		},
		{
			name:         "legacy-only row literal",
			hasLocal:     true,
			hasRemote:    false,
			availability: map[string]any{"local": true, "remote": false},
			want:         map[string]any{"catalog": true, "stream": true, "import": false, "local": true, "remote": false},
		},
		{
			name:         "explicit false stream overrides the sources",
			hasLocal:     false,
			hasRemote:    true,
			availability: map[string]any{"stream": false, "catalog": true},
			want:         map[string]any{"catalog": true, "stream": false, "import": true, "local": false, "remote": true},
		},
		{
			name:         "explicit true import overrides has_remote",
			hasLocal:     true,
			hasRemote:    false,
			availability: map[string]any{"import": true},
			want:         map[string]any{"catalog": true, "stream": true, "import": true, "local": true, "remote": false},
		},
		{
			name:         "stored local and remote are overridden by the columns",
			hasLocal:     false,
			hasRemote:    true,
			availability: map[string]any{"local": true, "remote": false},
			want:         map[string]any{"catalog": true, "stream": true, "import": true, "local": false, "remote": true},
		},
		{
			name:         "null values are falsy like Python bool(None)",
			hasLocal:     true,
			hasRemote:    true,
			availability: map[string]any{"catalog": nil, "stream": nil, "import": nil},
			want:         map[string]any{"catalog": false, "stream": false, "import": false, "local": true, "remote": true},
		},
		{
			name:         "extra keys are preserved",
			hasLocal:     false,
			hasRemote:    true,
			availability: map[string]any{"peer": "mirror", "sources": float64(2)},
			want:         map[string]any{"peer": "mirror", "sources": float64(2), "catalog": true, "stream": true, "import": true, "local": false, "remote": true},
		},
		{
			name:         "missing availability json",
			hasLocal:     false,
			hasRemote:    true,
			availability: nil,
			want:         map[string]any{"catalog": true, "stream": true, "import": true, "local": false, "remote": true},
		},
		{
			name:         "non-object availability json is ignored",
			hasLocal:     true,
			hasRemote:    false,
			availability: []any{"local"},
			want:         map[string]any{"catalog": true, "stream": true, "import": false, "local": true, "remote": false},
		},
		{
			name:         "availability json as raw bytes",
			hasLocal:     false,
			hasRemote:    true,
			availability: []byte(`{"stream": false}`),
			want:         map[string]any{"catalog": true, "stream": false, "import": true, "local": false, "remote": true},
		},
		{
			name:         "null source flags count as false",
			hasLocal:     nil,
			hasRemote:    nil,
			availability: map[string]any{},
			want:         map[string]any{"catalog": false, "stream": false, "import": false, "local": false, "remote": false},
		},
		{
			name:         "zero and empty values are falsy",
			hasLocal:     true,
			hasRemote:    false,
			availability: map[string]any{"catalog": float64(0), "stream": "", "import": []any{}},
			want:         map[string]any{"catalog": false, "stream": false, "import": false, "local": true, "remote": false},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			row := map[string]any{
				"has_local":         tt.hasLocal,
				"has_remote":        tt.hasRemote,
				"availability_json": tt.availability,
				"path":              nil,
				"bliss_vector":      nil,
			}

			finishLikedTrackRow(row)

			assert.Equal(t, tt.want, row["availability"])
			for _, key := range []string{"has_local", "has_remote", "availability_json"} {
				_, present := row[key]
				assert.False(t, present, "%s must not leak into the response", key)
			}
		})
	}
}

func TestFinishLikedTrackRowKeepsPathAndVectorShape(t *testing.T) {
	row := map[string]any{
		"has_local":         true,
		"has_remote":        false,
		"availability_json": map[string]any{},
		"path":              "/music/Artist/Album/01.flac",
		"bliss_vector":      []any{float64(1), float64(2)},
	}
	finishLikedTrackRow(row)
	assert.Equal(t, "Artist/Album/01.flac", row["relative_path"])
	assert.Equal(t, []float64{1, 2}, row["bliss_vector"])

	remote := map[string]any{
		"has_local":         false,
		"has_remote":        true,
		"availability_json": map[string]any{},
		"path":              nil,
		"bliss_vector":      nil,
	}
	finishLikedTrackRow(remote)
	assert.Equal(t, "", remote["relative_path"])
	assert.Nil(t, remote["bliss_vector"])
}

func TestLibraryCountsLikedTracksIncludesGlobalLikes(t *testing.T) {
	assert.Contains(t, userLibraryCountsQuery, "user_global_track_likes")

	saved := strings.Index(userLibraryCountsQuery, "AS saved_albums")
	liked := strings.Index(userLibraryCountsQuery, "AS liked_tracks")
	assert.Greater(t, saved, -1)
	assert.Greater(t, liked, saved)
	block := userLibraryCountsQuery[saved:liked]
	assert.Contains(t, block, "FROM user_global_track_likes WHERE user_id = $1")
	assert.Contains(t, block, "FROM user_liked_tracks legacy")
	assert.Contains(t, block, "ON global_track.local_track_id = legacy.track_id")
	assert.Contains(t, block, "projected.user_id IS NULL")
}
