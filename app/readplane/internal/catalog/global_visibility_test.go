package catalog

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestGlobalSearchDocumentsStatement(t *testing.T) {
	tests := []struct {
		name       string
		hidden     []string
		wantFilter bool
		wantArgs   int
	}{
		{name: "nothing hidden leaves the SQL unchanged", hidden: nil, wantArgs: 4},
		{name: "empty set leaves the SQL unchanged", hidden: []string{}, wantArgs: 4},
		{name: "hidden peers add the keep predicate and one array arg", hidden: []string{"11111111-1111-1111-1111-111111111111"}, wantFilter: true, wantArgs: 5},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			sql, args := globalSearchDocumentsStatement(tt.hidden, "q", "%q%", "%q%", 10)

			assert.Len(t, args, tt.wantArgs)
			assert.NotContains(t, sql, "@@VISIBILITY@@")
			assert.Equal(t, tt.wantFilter, strings.Contains(sql, "global_catalog_sources vis"))
			if tt.wantFilter {
				assert.Contains(t, sql, "document.has_local OR EXISTS")
				assert.Contains(t, sql, "vis.entity_type = document.entity_type")
				assert.Contains(t, sql, "vis.global_entity_uid = document.global_entity_uid")
				assert.Contains(t, sql, "vis.source_kind = 'federated' AND vis.source_deleted_at IS NULL")
				assert.Contains(t, sql, "vis.node_uid <> ALL(CAST($5::text[] AS uuid[]))")
				assert.Equal(t, tt.hidden, args[4])
				assert.NotContains(t, sql, "11111111", "uids must be bound, never interpolated")
			} else {
				assert.Equal(t, strings.ReplaceAll(globalSearchDocumentsSQL, "@@VISIBILITY@@", ""), sql)
			}
		})
	}
}

func TestLegacySearchSQL(t *testing.T) {
	tests := []struct {
		kind  string
		alias string
		uid   string
	}{
		{kind: "artist", alias: "a", uid: "global_artist_uid"},
		{kind: "album", alias: "a", uid: "global_album_uid"},
		{kind: "track", alias: "t", uid: "global_track_uid"},
	}
	for _, tt := range tests {
		t.Run(tt.kind+" unchanged when nothing hidden", func(t *testing.T) {
			sql := legacySearchSQL(tt.kind, "")

			assert.NotContains(t, sql, "@@OPEN@@")
			assert.NotContains(t, sql, "@@CLOSE@@")
			assert.NotContains(t, sql, "@@SKIP@@")
			assert.NotContains(t, sql, "global_catalog_sources vis")
			assert.NotContains(t, sql, "node_uid")
			assert.NotContains(t, sql, "$5")
			original := map[string]string{"artist": globalSearchLegacyArtistSQL, "album": globalSearchLegacyAlbumSQL, "track": globalSearchLegacyTrackSQL}[tt.kind]
			original = strings.NewReplacer("@@OPEN@@", "", "@@CLOSE@@", "", "@@SKIP@@", "").Replace(original)
			assert.Equal(t, original, sql)
		})
		t.Run(tt.kind+" filters hidden peers", func(t *testing.T) {
			sql := legacySearchSQL(tt.kind, "$5")

			assert.Contains(t, sql, tt.alias+".has_local OR EXISTS")
			assert.Contains(t, sql, "vis.entity_type = '"+tt.kind+"'")
			assert.Contains(t, sql, "vis.global_entity_uid = "+tt.alias+"."+tt.uid)
			assert.Contains(t, sql, "vis.node_uid <> ALL(CAST($5::text[] AS uuid[]))")
			// The text predicate stays grouped so the keep-predicate ANDs with all of it.
			assert.Contains(t, sql, "AND (")
			assert.Contains(t, sql, "ESCAPE '\\')")
		})
	}
}

func TestLegacyTrackQualitySkipIsNullSafe(t *testing.T) {
	hiddenSQL := legacySearchSQL("track", "$5")
	skip := "AND (source.node_uid IS NULL OR source.node_uid <> ALL(CAST($5::text[] AS uuid[])))"

	assert.Contains(t, hiddenSQL, skip, "local sources have a NULL node_uid and must pass the skip")
	lateral := hiddenSQL[strings.Index(hiddenSQL, "LEFT JOIN LATERAL"):strings.Index(hiddenSQL, ") preferred_quality")]
	assert.Contains(t, lateral, skip)
	assert.Contains(t, lateral, "ORDER BY (source.source_kind = 'local') DESC")

	assert.NotContains(t, legacySearchSQL("track", ""), "node_uid")
	assert.NotContains(t, legacySearchSQL("artist", "$5"), "source.node_uid")
}

func TestHiddenPeerCacheMemo(t *testing.T) {
	now := time.Date(2026, 11, 28, 12, 0, 0, 0, time.UTC)
	loads := 0
	peers := []string{"p1"}
	var loadErr error
	cache := &hiddenPeerCache{
		now: func() time.Time { return now },
		load: func(context.Context) ([]string, error) {
			loads++
			return peers, loadErr
		},
	}
	ctx := context.Background()
	steps := []struct {
		name      string
		advance   time.Duration
		set       []string
		wantPeers []string
		wantLoads int
	}{
		{name: "first call loads", wantPeers: []string{"p1"}, wantLoads: 1},
		{name: "within the TTL reuses the memo", advance: 4 * time.Second, set: []string{"p2"}, wantPeers: []string{"p1"}, wantLoads: 1},
		{name: "after the TTL reloads", advance: 2 * time.Second, wantPeers: []string{"p2"}, wantLoads: 2},
		{name: "empty result is memoised too", advance: 6 * time.Second, set: []string{}, wantPeers: []string{}, wantLoads: 3},
		{name: "empty memo reused", advance: time.Second, set: []string{"p3"}, wantPeers: []string{}, wantLoads: 3},
	}
	for _, step := range steps {
		now = now.Add(step.advance)
		if step.set != nil {
			peers = step.set
		}
		got, err := cache.get(ctx, nil)
		require.NoError(t, err, step.name)
		assert.Equal(t, step.wantPeers, got, step.name)
		assert.Equal(t, step.wantLoads, loads, step.name)
	}

	now = now.Add(10 * time.Second)
	loadErr = errors.New("db down")
	_, err := cache.get(ctx, nil)
	assert.Error(t, err, "a failed lookup is surfaced, never treated as nothing hidden")
	loadErr = nil
	peers = []string{"p4"}
	got, err := cache.get(ctx, nil)
	require.NoError(t, err)
	assert.Equal(t, []string{"p4"}, got, "an error is not memoised")
}

func TestHiddenPeersSQLMatchesLeaseValidity(t *testing.T) {
	assert.Contains(t, hiddenPeersSQL, "NOT (c.lease_revoked_at IS NULL")
	assert.Contains(t, hiddenPeersSQL, "c.lease_expires_at IS NULL OR c.lease_expires_at > NOW()")
}

func TestHiddenPeersSQLRequiresALiveFederatedSource(t *testing.T) {
	// A peer with nothing live to hide must stay out of the set, so listings
	// keep their unfiltered SQL. Mirrors federation_visibility.HIDDEN_PEERS_SQL.
	sql := strings.Join(strings.Fields(hiddenPeersSQL), " ")
	tests := []struct {
		name string
		want string
	}{
		{name: "an existence check on the peer's sources", want: "AND EXISTS (SELECT 1 FROM global_catalog_sources live WHERE live.node_uid = c.node_uid"},
		{name: "federated sources only", want: "live.source_kind = 'federated'"},
		{name: "tombstoned sources do not count", want: "live.source_deleted_at IS NULL"},
		{name: "stale sources do not count", want: "NOT live.source_stale"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			assert.Contains(t, sql, tt.want)
		})
	}
}

func TestGlobalSearchDocumentsUsesValidLikeEscape(t *testing.T) {
	sql, _ := globalSearchDocumentsStatement(nil, "q", "%q%", "%q%", 10)

	assert.Contains(t, sql, `ILIKE $2 ESCAPE '\'`)
	assert.Contains(t, sql, `ILIKE $3 ESCAPE '\'`)
	assert.NotContains(t, sql, `ESCAPE '\\'`, "a two-character escape is rejected by PostgreSQL (22025)")
}
