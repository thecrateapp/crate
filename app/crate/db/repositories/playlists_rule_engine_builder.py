from __future__ import annotations

from crate.db.repositories.playlists_rule_engine_config import (
    FACET_FIELDS,
    FIELD_COLUMNS,
    LIKE_ESCAPE,
    TEXT_FIELDS,
    escape_like,
)
from crate.db.repositories.playlists_rule_engine_genre import (
    build_genre_relevance_expression,
)


_FACET_POSITIVE_OPS = frozenset({"eq", "in", "contains"})
_FACET_NEGATIVE_OPS = frozenset({"neq", "not_contains"})
_FACET_CONTAINS_OPS = frozenset({"contains", "not_contains"})


def split_pipe_values(value: str) -> list[str]:
    return [item.strip() for item in value.split("|") if item.strip()]


def _facet_rule_values(value) -> list[str]:
    if isinstance(value, list):
        items = [item for item in value if item is not None]
    elif isinstance(value, str) and "|" in value:
        items = split_pipe_values(value)
    else:
        items = [value]
    return [str(item).strip() for item in items if str(item).strip()]


def _facet_condition(
    dimension: str, op: str, value, params: dict, next_param
) -> str | None:
    """Match an artist facet by slug, display name or alias.

    ``eq``/``neq`` compare case-insensitively but literally; ``contains`` and
    ``not_contains`` match substrings. User text never acts as a wildcard.
    """
    if op not in _FACET_POSITIVE_OPS | _FACET_NEGATIVE_OPS:
        return None
    comparisons: list[str] = []
    for item in _facet_rule_values(value):
        value_param = next_param("facet_value")
        literal = escape_like(item)
        params[value_param] = f"%{literal}%" if op in _FACET_CONTAINS_OPS else literal
        match = f"ILIKE :{value_param} {LIKE_ESCAPE}"
        comparisons.append(f"""(
            facet.slug {match}
            OR facet.name {match}
            OR EXISTS (
                SELECT 1
                FROM genre_taxonomy_facet_aliases alias
                JOIN genre_taxonomy_facet_values canonical
                  ON canonical.id = alias.facet_id
                WHERE alias.dimension = facet.dimension
                  AND canonical.slug = facet.slug
                  AND (alias.alias_slug {match} OR alias.alias_name {match})
            )
        )""")
    if not comparisons:
        return None
    dimension_param = next_param("facet_dimension")
    params[dimension_param] = dimension
    exists = (
        "EXISTS (SELECT 1 FROM artist_facet_assignments facet "
        "WHERE facet.artist_id = a_artist.id "
        f"AND facet.dimension = :{dimension_param} "
        f"AND ({' OR '.join(comparisons)}))"
    )
    return f"NOT ({exists})" if op in _FACET_NEGATIVE_OPS else exists


def build_rule_conditions(
    rule_list: list[dict], match_mode: str
) -> tuple[str, dict, list[str]]:
    conditions: list[str] = []
    genre_score_exprs: list[str] = []
    params: dict = {}
    param_idx = 0

    def next_param(prefix: str = "p") -> str:
        nonlocal param_idx
        param_idx += 1
        return f"{prefix}_{param_idx}"

    for rule in rule_list:
        field = rule.get("field", "")
        op = rule.get("op", "")
        value = rule.get("value")
        if value is None:
            continue
        facet_dimension = FACET_FIELDS.get(field)
        if facet_dimension:
            condition = _facet_condition(facet_dimension, op, value, params, next_param)
            if condition:
                conditions.append(condition)
            continue
        col = FIELD_COLUMNS.get(field)
        if not col:
            continue

        if field == "genre" and op == "contains":
            values = (
                split_pipe_values(value)
                if isinstance(value, str) and "|" in value
                else [str(value)]
            )
            score_expr = build_genre_relevance_expression(values, params, next_param)
            conditions.append(f"({score_expr}) > 0")
            genre_score_exprs.append(score_expr)
            continue

        if isinstance(value, str) and "|" in value and op in {"eq", "contains"}:
            values = split_pipe_values(value)
            placeholders: list[str] = []
            for item in values:
                param = next_param("v")
                params[param] = item
                placeholders.append(f":{param}")
            conditions.append(f"{col} IN ({','.join(placeholders)})")
            continue

        if op == "eq":
            param = next_param("v")
            if field in TEXT_FIELDS:
                conditions.append(f"{col} ILIKE :{param} {LIKE_ESCAPE}")
                params[param] = escape_like(str(value))
            else:
                conditions.append(f"{col} = :{param}")
                params[param] = value
        elif op == "neq":
            param = next_param("v")
            conditions.append(f"{col} != :{param}")
            params[param] = value
        elif op == "contains":
            param = next_param("v")
            conditions.append(f"{col} ILIKE :{param} {LIKE_ESCAPE}")
            params[param] = f"%{escape_like(str(value))}%"
        elif op == "not_contains":
            param = next_param("v")
            conditions.append(f"{col} NOT ILIKE :{param} {LIKE_ESCAPE}")
            params[param] = f"%{escape_like(str(value))}%"
        elif op == "gte":
            param = next_param("v")
            conditions.append(f"{col} >= :{param}")
            params[param] = value
        elif op == "lte":
            param = next_param("v")
            conditions.append(f"{col} <= :{param}")
            params[param] = value
        elif (
            op == "between"
            and isinstance(value, list)
            and len(value) >= 2
            and value[0] is not None
            and value[1] is not None
        ):
            p_lo, p_hi = next_param("lo"), next_param("hi")
            conditions.append(f"{col} BETWEEN :{p_lo} AND :{p_hi}")
            params[p_lo] = value[0]
            params[p_hi] = value[1]
        elif op == "in" and isinstance(value, list):
            placeholders: list[str] = []
            for item in value:
                if item is None:
                    continue
                param = next_param("v")
                params[param] = item
                placeholders.append(f":{param}")
            if placeholders:
                conditions.append(f"{col} IN ({','.join(placeholders)})")

    joiner = " AND " if match_mode == "all" else " OR "
    where = joiner.join(conditions) if conditions else "1=1"
    return where, params, genre_score_exprs


__all__ = [
    "build_rule_conditions",
    "split_pipe_values",
]
