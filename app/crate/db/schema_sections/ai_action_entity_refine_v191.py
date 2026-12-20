"""Admit the scene and label refinement AI actions (191).

Like revisions 174 and 183, this only widens the four action CHECKs. Bindings are
not seeded: an active configuration leaves a new action unbound (disabled) until
an admin binds it, and the legacy configuration resolves it from the environment.
"""

from crate.db.schema_sections.ai_action_error_inbox_v145 import _action_checks
from crate.db.schema_sections.entities_v183 import V183_ACTIONS_SQL

V191_NEW_ACTIONS = ("scenes.refine", "labels.refine")
V191_ACTIONS_SQL = V183_ACTIONS_SQL + "".join(
    f",'{action_id}'" for action_id in V191_NEW_ACTIONS
)


def create_ai_action_entity_refine_v191_schema(cur) -> None:
    _action_checks(cur, V191_ACTIONS_SQL, keep_history=False)


def drop_ai_action_entity_refine_v191_schema(cur) -> None:
    """Restore the v183 list; delete the new bindings, keep their history."""
    new_actions = ",".join(f"'{action_id}'" for action_id in V191_NEW_ACTIONS)
    cur.execute(f"DELETE FROM ai_action_bindings WHERE action_id IN ({new_actions})")
    _action_checks(cur, V183_ACTIONS_SQL, keep_history=True)


__all__ = [
    "V191_ACTIONS_SQL",
    "V191_NEW_ACTIONS",
    "create_ai_action_entity_refine_v191_schema",
    "drop_ai_action_entity_refine_v191_schema",
]
