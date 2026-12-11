package catalog

import (
	"context"
	"strings"
	"sync"
	"time"

	"github.com/thecrateapp/crate/app/readplane/internal/postgres"
)

// hiddenPeersTTL mirrors crate.db.queries.federation_visibility.HIDDEN_PEERS_TTL_S.
const hiddenPeersTTL = 5 * time.Second

// hiddenPeersSQL selects peers whose metadata lease is revoked or expired and
// that still have a live federated source: a peer with nothing live to hide
// changes no keep-predicate result, so listings keep their unfiltered SQL.
// Peers without a cursor row are never hidden. Keep in sync with
// crate.db.queries.federation_visibility.HIDDEN_PEERS_SQL (a Python test
// compares the two) and crate.federation.leases.lease_valid_sql.
const hiddenPeersSQL = `
	SELECT node_uid::text AS node_uid
	FROM federation_catalog_cursors c
	WHERE NOT (c.lease_revoked_at IS NULL AND (c.lease_expires_at IS NULL OR c.lease_expires_at > NOW()))
	AND EXISTS (SELECT 1 FROM global_catalog_sources live
	            WHERE live.node_uid = c.node_uid AND live.source_kind = 'federated'
	            AND live.source_deleted_at IS NULL AND NOT live.source_stale)
`

// hiddenPeerCache memoises the hidden-peer set for hiddenPeersTTL. The zero
// value is ready to use; now and load are injectable for tests.
type hiddenPeerCache struct {
	mu      sync.Mutex
	expires time.Time
	peers   []string
	now     func() time.Time
	load    func(context.Context) ([]string, error)
}

func (c *hiddenPeerCache) get(ctx context.Context, fallback func(context.Context) ([]string, error)) ([]string, error) {
	now := time.Now
	if c.now != nil {
		now = c.now
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.peers != nil && now().Before(c.expires) {
		return c.peers, nil
	}
	load := c.load
	if load == nil {
		load = fallback
	}
	peers, err := load(ctx)
	if err != nil {
		return nil, err
	}
	if peers == nil {
		peers = []string{}
	}
	c.peers = peers
	c.expires = now().Add(hiddenPeersTTL)
	return peers, nil
}

// hiddenPeerUIDs returns the peers hidden from discovery listings.
func (s *Store) hiddenPeerUIDs(ctx context.Context) ([]string, error) {
	return s.hiddenPeers.get(ctx, func(ctx context.Context) ([]string, error) {
		ctx, cancel := postgres.WithTimeout(ctx, s.queryTimeout)
		defer cancel()
		rows, err := rowsToMaps(s.pool.Query(ctx, hiddenPeersSQL))
		if err != nil {
			return nil, err
		}
		peers := make([]string, 0, len(rows))
		for _, row := range rows {
			if uid := stringValue(row["node_uid"]); uid != "" {
				peers = append(peers, uid)
			}
		}
		return peers, nil
	})
}

// remoteVisibilitySQL keeps entities that are local or have a live federated
// source on a visible peer. paramRef is the placeholder (e.g. "$5") of the
// hidden-peer text[] parameter. typeExpr is a SQL literal or column reference.
func remoteVisibilitySQL(alias, uidColumn, typeExpr, paramRef string) string {
	return "(" + alias + ".has_local OR EXISTS (SELECT 1 FROM global_catalog_sources vis " +
		"WHERE vis.entity_type = " + typeExpr + " " +
		"AND vis.global_entity_uid = " + alias + "." + uidColumn + " " +
		"AND vis.source_kind = 'federated' AND vis.source_deleted_at IS NULL " +
		"AND NOT vis.source_stale " +
		"AND vis.node_uid <> ALL(CAST(" + paramRef + "::text[] AS uuid[]))))"
}

// hiddenSourceSkipSQL drops one source row of a hidden peer. NULL-safe so
// local sources (no node_uid) always pass.
func hiddenSourceSkipSQL(alias, paramRef string) string {
	return "AND (" + alias + ".node_uid IS NULL OR " + alias +
		".node_uid <> ALL(CAST(" + paramRef + "::text[] AS uuid[])))"
}

// renderSearchSQL substitutes @@NAME@@ placeholders.
func renderSearchSQL(template string, repl map[string]string) string {
	pairs := make([]string, 0, len(repl)*2)
	for name, value := range repl {
		pairs = append(pairs, "@@"+name+"@@", value)
	}
	return strings.NewReplacer(pairs...).Replace(template)
}
