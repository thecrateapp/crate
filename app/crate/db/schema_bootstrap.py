"""Idempotent schema bootstrap for fresh installs and bridge upgrades."""

from crate.db.schema_sections import (
    create_acquisition_schema,
    create_activity_schema,
    create_auth_schema,
    create_core_schema,
    create_curation_schema,
    create_library_schema,
)
from crate.db.schema_sections.agent_access_v109 import create_agent_access_v109_schema
from crate.db.schema_sections.agent_admin_v113 import create_agent_admin_v113_schema
from crate.db.schema_sections.agent_commands_v111 import (
    create_agent_commands_v111_schema,
)
from crate.db.schema_sections.agent_library_v114 import create_agent_library_v114_schema
from crate.db.schema_sections.agent_operations_v115 import (
    create_agent_operations_v115_schema,
)
from crate.db.schema_sections.ai_configuration_v120 import (
    create_ai_configuration_v120_schema,
)
from crate.db.schema_sections.ai_configuration_v121 import (
    create_ai_default_model_v121_schema,
)
from crate.db.schema_sections.editorial_v116 import create_editorial_v116_schema
from crate.db.schema_sections.mcp_oauth_v112 import create_mcp_oauth_v112_schema
from crate.db.schema_sections.show_extraction_v119 import (
    create_show_extraction_v119_schema,
)
from crate.db.schema_sections.show_plans_v118 import create_show_plans_v118_schema
from crate.db.schema_sections.shows_v117 import create_shows_v117_schema


def create_schema(cur):
    """Define the final schema shape for every table.

    New installs get all columns from the start. Existing installs that already
    have the tables will get missing columns added via the legacy bridge
    migrations and then Alembic-managed revisions.
    """

    cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    cur.execute("CREATE SEQUENCE IF NOT EXISTS library_artists_id_seq")

    create_core_schema(cur)
    create_auth_schema(cur)
    create_agent_access_v109_schema(cur)
    create_agent_commands_v111_schema(cur)
    create_mcp_oauth_v112_schema(cur)
    create_agent_admin_v113_schema(cur)
    create_library_schema(cur)
    create_agent_library_v114_schema(cur)
    create_agent_operations_v115_schema(cur)
    cur.execute(
        """
        DELETE FROM stream_variants sv
        WHERE sv.track_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM library_tracks lt WHERE lt.id = sv.track_id
          )
        """
    )
    cur.execute(
        """
        DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'fk_stream_variants_track'
                  AND conrelid = 'stream_variants'::regclass
            ) THEN
                ALTER TABLE stream_variants
                ADD CONSTRAINT fk_stream_variants_track
                FOREIGN KEY (track_id) REFERENCES library_tracks(id) ON DELETE CASCADE;
            END IF;
        END $$;
        """
    )
    create_acquisition_schema(cur)
    create_curation_schema(cur)
    create_activity_schema(cur)
    create_editorial_v116_schema(cur)
    create_shows_v117_schema(cur)
    create_show_plans_v118_schema(cur)
    create_show_extraction_v119_schema(cur)

    # The shared vault was introduced by migration029; bootstrap now needs it
    # before AI connection FKs. Keep the existing029 definition compatible.
    cur.execute("""CREATE TABLE IF NOT EXISTS credential_secrets (
        secret_ref TEXT PRIMARY KEY, scope TEXT NOT NULL, ciphertext TEXT NOT NULL,
        expires_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL, revoked_at TIMESTAMPTZ)""")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_credential_secrets_scope ON credential_secrets(scope)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_credential_secrets_expires ON credential_secrets(expires_at) WHERE expires_at IS NOT NULL"
    )
    create_ai_configuration_v120_schema(cur)
    create_ai_default_model_v121_schema(cur)
    from crate.db.schema_sections.agent_acquisition_v132 import (
        create_agent_acquisition_v132_schema,
    )

    create_agent_acquisition_v132_schema(cur)
    from crate.db.schema_sections.agent_telegram_v133 import (
        create_agent_telegram_v133_schema,
    )

    create_agent_telegram_v133_schema(cur)
    from crate.db.schema_sections.operator_generations_v134 import (
        create_operator_generations_v134_schema,
    )

    create_operator_generations_v134_schema(cur)
    from crate.db.schema_sections.metric_minutes_v141 import (
        create_metric_minute_snapshots_v141_schema,
    )

    create_metric_minute_snapshots_v141_schema(cur)
    from crate.db.schema_sections.error_inbox_v143 import (
        create_error_inbox_v143_schema,
    )

    create_error_inbox_v143_schema(cur)
    from crate.db.schema_sections.error_inbox_grant_v144 import (
        create_error_inbox_grant_v144_schema,
    )

    create_error_inbox_grant_v144_schema(cur)
    from crate.db.schema_sections.ai_action_error_inbox_v145 import (
        create_ai_action_error_inbox_v145_schema,
    )

    create_ai_action_error_inbox_v145_schema(cur)
    from crate.db.schema_sections.error_inbox_auto_triage_v146 import (
        create_error_inbox_auto_triage_v146_schema,
    )

    create_error_inbox_auto_triage_v146_schema(cur)
    from crate.db.schema_sections.ai_action_smart_mix_refine_v151 import (
        create_ai_action_smart_mix_refine_v151_schema,
    )

    create_ai_action_smart_mix_refine_v151_schema(cur)
    from crate.db.schema_sections.smart_mix_refined_plans_v152 import (
        create_smart_mix_refined_plans_v152_schema,
    )

    create_smart_mix_refined_plans_v152_schema(cur)
    from crate.db.schema_sections.ai_openai_compatible_v153 import (
        create_ai_openai_compatible_v153_schema,
    )

    create_ai_openai_compatible_v153_schema(cur)
    from crate.db.schema_sections.error_fix_runs_v154 import (
        create_error_fix_runs_v154_schema,
    )

    create_error_fix_runs_v154_schema(cur)
    from crate.db.schema_sections.smart_mix_backfill_candidates_v155 import (
        create_smart_mix_backfill_candidates_v155_schema,
    )

    create_smart_mix_backfill_candidates_v155_schema(cur)
    from crate.db.schema_sections.smart_mix_stems_v156 import (
        create_smart_mix_stems_v156_schema,
    )

    create_smart_mix_stems_v156_schema(cur)
    from crate.db.schema_sections.smart_mix_playlists_v157 import (
        create_smart_mix_playlists_v157_schema,
    )

    create_smart_mix_playlists_v157_schema(cur)
    from crate.db.schema_sections.smart_mix_stem_files_v158 import (
        create_smart_mix_stem_files_v158_schema,
    )

    create_smart_mix_stem_files_v158_schema(cur)
    from crate.db.schema_sections.backup_runs_v162 import (
        create_backup_runs_v162_schema,
    )

    create_backup_runs_v162_schema(cur)
    from crate.db.schema_sections.backup_destinations_v163 import (
        create_backup_destinations_v163_schema,
    )

    create_backup_destinations_v163_schema(cur)
    from crate.db.schema_sections.backup_policies_v164 import (
        create_backup_policies_v164_schema,
    )

    create_backup_policies_v164_schema(cur)
    from crate.db.schema_sections.backup_destination_snapshots_v165 import (
        create_backup_destination_snapshots_v165_schema,
    )

    create_backup_destination_snapshots_v165_schema(cur)
    from crate.db.schema_sections.decks_cues_v166 import (
        create_decks_cues_v166_schema,
    )

    create_decks_cues_v166_schema(cur)
    from crate.db.schema_sections.auth_v167 import (
        create_users_password_change_required_v167_schema,
    )

    create_users_password_change_required_v167_schema(cur)
    from crate.db.schema_sections.account_data_v168 import (
        create_account_data_v168_schema,
    )

    create_account_data_v168_schema(cur)
    from crate.db.schema_sections.ai_provider_templates_v173 import (
        create_ai_provider_templates_v173_schema,
    )

    create_ai_provider_templates_v173_schema(cur)

    from crate.db.schema_sections.ai_action_artist_facets_v174 import (
        create_ai_action_artist_facets_v174_schema,
    )

    create_ai_action_artist_facets_v174_schema(cur)

    from crate.db.schema_sections.artist_facets_v175 import (
        create_artist_facets_v175_schema,
    )

    create_artist_facets_v175_schema(cur)

    from crate.db.schema_sections.artist_facet_assignments_v176 import (
        create_artist_facet_assignments_v176_schema,
    )

    create_artist_facet_assignments_v176_schema(cur)

    from crate.db.schema_sections.artist_facet_provenance_v177 import (
        create_artist_facet_provenance_v177_schema,
    )

    create_artist_facet_provenance_v177_schema(cur)

    from crate.db.schema_sections.artist_facet_value_alias_dimensions_v178 import (
        create_artist_facet_value_alias_dimensions_v178_schema,
    )

    create_artist_facet_value_alias_dimensions_v178_schema(cur)

    from crate.db.schema_sections.catalog_facets_v179 import (
        create_catalog_facets_v179_schema,
    )

    create_catalog_facets_v179_schema(cur)

    from crate.db.schema_sections.artist_facet_assignments_v180 import (
        create_artist_facet_assignments_v180_schema,
    )

    create_artist_facet_assignments_v180_schema(cur)

    from crate.db.schema_sections.catalog_registry_v181 import (
        create_catalog_registry_v181_schema,
    )

    create_catalog_registry_v181_schema(cur)

    from crate.db.schema_sections.catalog_suppressions_v182 import (
        create_catalog_suppressions_v182_schema,
    )

    create_catalog_suppressions_v182_schema(cur)

    from crate.db.schema_sections.entities_v183 import create_entities_v183_schema

    create_entities_v183_schema(cur)

    from crate.db.schema_sections.entity_covers_v189 import (
        create_entity_covers_v189_schema,
    )

    create_entity_covers_v189_schema(cur)

    from crate.db.schema_sections.activity_v190 import (
        create_user_facet_stats_v190_schema,
    )

    create_user_facet_stats_v190_schema(cur)

    from crate.db.schema_sections.ai_action_entity_refine_v191 import (
        create_ai_action_entity_refine_v191_schema,
    )

    create_ai_action_entity_refine_v191_schema(cur)

    from crate.db.schema_sections.soulseek_discography_v192 import (
        create_soulseek_discography_v192_schema,
    )

    create_soulseek_discography_v192_schema(cur)
