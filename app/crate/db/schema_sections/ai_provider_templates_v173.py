"""Pin NVIDIA NIM and Kimi Code API origins (revision/section v173)."""

from crate.db.schema_sections.ai_openai_compatible_v153 import (
    V153_MAX_MANIFEST_ENTRIES,
    V153_PROVIDERS_SQL,
    V153_TEMPLATE_ORIGINS,
    create_ai_openai_compatible_v153_schema,
)

V173_TEMPLATE_ORIGINS = {
    **V153_TEMPLATE_ORIGINS,
    "moonshot_code": ("https://api.kimi.ai", "/coding/v1"),
    "nvidia_nim": ("https://integrate.api.nvidia.com", "/v1"),
}
V173_TEMPLATES = (*V173_TEMPLATE_ORIGINS, "custom")
V173_PATH_PREFIXES = tuple(
    dict.fromkeys(prefix for _, prefix in V173_TEMPLATE_ORIGINS.values())
)

_TABLE = "ai_provider_connections"
_PROVIDER_CHECK = "ai_provider_connections_provider_check"
_SHAPE_CHECK = "ai_provider_connections_openai_compatible_check"
_NEW_TEMPLATES = ("moonshot_code", "nvidia_nim")


def _quoted(values) -> str:
    return ",".join(f"'{value}'" for value in values)


def _drop_provider_checks(cur) -> None:
    cur.execute(f"""DO $$ DECLARE c record; BEGIN
        FOR c IN SELECT conname FROM pg_constraint
            WHERE conrelid = '{_TABLE}'::regclass AND contype = 'c'
              AND position('provider' in pg_get_constraintdef(oid)) > 0
        LOOP
            EXECUTE 'ALTER TABLE {_TABLE} DROP CONSTRAINT ' || quote_ident(c.conname);
        END LOOP; END $$""")


def _shape_expression() -> str:
    pinned = " AND ".join(
        f"(template IS DISTINCT FROM '{template}' OR "
        f"(endpoint = '{origin}' AND path_prefix = '{prefix}'))"
        for template, (origin, prefix) in V173_TEMPLATE_ORIGINS.items()
    )
    return (
        "(provider = 'openai_compatible') = (template IS NOT NULL)"
        " AND (provider = 'openai_compatible') = (path_prefix IS NOT NULL)"
        f" AND (template IS NULL OR template IN ({_quoted(V173_TEMPLATES)}))"
        f" AND (path_prefix IS NULL OR path_prefix IN ({_quoted(V173_PATH_PREFIXES)}))"
        " AND (provider <> 'openai_compatible'"
        " OR (endpoint IS NOT NULL AND secret_source <> 'environment'))"
        " AND jsonb_typeof(model_manifest) = 'array'"
        f" AND jsonb_array_length(model_manifest) <= {V153_MAX_MANIFEST_ENTRIES}"
        " AND (provider = 'openai_compatible' OR model_manifest = '[]'::jsonb)"
        f" AND {pinned}"
    )


def create_ai_provider_templates_v173_schema(cur) -> None:
    """Replace the v153 shape check with the expanded fixed-origin allowlist."""
    create_ai_openai_compatible_v153_schema(cur)
    _drop_provider_checks(cur)
    cur.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_PROVIDER_CHECK} "
        f"CHECK (provider IN ({V153_PROVIDERS_SQL}))"
    )
    cur.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_SHAPE_CHECK} "
        f"CHECK ({_shape_expression()})"
    )


def drop_ai_provider_templates_v173_schema(cur) -> None:
    """Remove unused v172 connections and restore the v153 template constraint."""
    cur.execute(f"""WITH removed AS (
        DELETE FROM {_TABLE} c WHERE c.template IN ({_quoted(_NEW_TEMPLATES)})
          AND NOT EXISTS (SELECT 1 FROM ai_profile_versions v WHERE v.connection_id = c.id)
          AND NOT EXISTS (SELECT 1 FROM ai_invocations i WHERE i.connection_id = c.id)
          AND NOT EXISTS (SELECT 1 FROM ai_usage_daily u WHERE u.connection_id = c.id)
        RETURNING c.secret_ref)
        DELETE FROM credential_secrets
        WHERE secret_ref IN (SELECT secret_ref FROM removed WHERE secret_ref IS NOT NULL)""")
    cur.execute(f"""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM {_TABLE} WHERE template IN ({_quoted(_NEW_TEMPLATES)})) THEN
            RAISE EXCEPTION 'NVIDIA NIM or Kimi Code connections with AI history remain';
        END IF; END $$""")
    create_ai_openai_compatible_v153_schema(cur)


__all__ = [
    "V173_PATH_PREFIXES",
    "V173_TEMPLATE_ORIGINS",
    "V173_TEMPLATES",
    "create_ai_provider_templates_v173_schema",
    "drop_ai_provider_templates_v173_schema",
]
