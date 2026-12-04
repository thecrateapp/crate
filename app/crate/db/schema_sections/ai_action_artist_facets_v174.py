"""Admit the manual artist facet inference AI action (174)."""

from crate.db.schema_sections.ai_action_smart_mix_refine_v151 import (
    V151_ACTIONS_SQL,
)
from crate.db.schema_sections.ai_action_error_inbox_v145 import _action_checks

V174_NEW_ACTIONS = ("artists.facets.infer",)
V174_ACTIONS_SQL = V151_ACTIONS_SQL + "".join(
    f",'{action_id}'" for action_id in V174_NEW_ACTIONS
)


def create_ai_action_artist_facets_v174_schema(cur) -> None:
    _action_checks(cur, V174_ACTIONS_SQL, keep_history=False)


def drop_ai_action_artist_facets_v174_schema(cur) -> None:
    cur.execute("DELETE FROM ai_action_bindings WHERE action_id='artists.facets.infer'")
    _action_checks(cur, V151_ACTIONS_SQL, keep_history=True)
