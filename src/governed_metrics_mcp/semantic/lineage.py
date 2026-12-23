"""Which BioGuardia Gold models stand behind a table, from ODP's `manifest.json`.

Only a dbt model in `iceberg.bioguardia_*` is ever named. What those models read from anywhere else
is a count (rule 2).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from governed_metrics_mcp.semantic.manifest import (
    GOLD_SCHEMA_PREFIX,
    READ_CATALOG,
    SOURCE_CATALOG,
    ManifestError,
)
from governed_metrics_mcp.semantic.published import MANIFEST_FILE


@dataclass(frozen=True)
class LineageModel:
    name: str
    table: str
    read_directly: bool


@dataclass(frozen=True)
class Lineage:
    models: list[LineageModel]
    outside_gold: int


def _gold_table(node: Mapping) -> str | None:
    """The table a BioGuardia Gold model is read from; None for every other node."""
    model = (node["resource_type"], node["database"]) == ("model", SOURCE_CATALOG)
    if not (model and node["schema"].startswith(GOLD_SCHEMA_PREFIX)):
        return None
    return f"{READ_CATALOG}.{node['schema']}.{node['alias']}"


class LineageIndex:
    """The lineage of every BioGuardia Gold table of one build, checked when it is loaded."""

    def __init__(self, manifest_json: bytes, required_tables: Iterable[str]) -> None:
        """Raise `ManifestError` if the file is invalid or lacks one of `required_tables`."""
        try:
            doc = json.loads(manifest_json)
            nodes = {**doc["nodes"], **doc["sources"]}
            tables = {node_id: _gold_table(node) for node_id, node in nodes.items()}
            gold = {node_id: table for node_id, table in tables.items() if table is not None}
            self._names = {table: nodes[node_id]["name"] for node_id, table in gold.items()}
            # A parent that is in neither section raises a KeyError: it could be a Gold model.
            parents = {
                table: [(parent, tables[parent]) for parent in doc["parent_map"][node_id]]
                for node_id, table in gold.items()
            }
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            # The type alone: the text can hold the name of a table outside Gold.
            raise ManifestError(
                f"{MANIFEST_FILE} is not a valid dbt manifest: {type(exc).__name__}"
            ) from exc
        self._parents = parents
        if missing := sorted(set(required_tables) - set(self._names)):
            raise ManifestError(f"{MANIFEST_FILE} has no model for {', '.join(missing)}")

    def behind(self, tables: Iterable[str]) -> Lineage:
        """The Gold models behind `tables`, and how many other tables those models read.

        The count stops at the edge of BioGuardia Gold: what feeds those other tables is not in it
        (Filipe's decision, 2026-12-22).
        """
        direct = set(tables)
        found, outside, todo = set(), set(), list(direct)
        while todo:
            table = todo.pop()
            if table in found:
                continue
            found.add(table)
            for parent, parent_table in self._parents[table]:
                if parent_table is None:
                    outside.add(parent)
                else:
                    todo.append(parent_table)
        models = [LineageModel(self._names[table], table, table in direct) for table in found]
        models.sort(key=lambda model: (not model.read_directly, model.table))
        return Lineage(models, len(outside))
