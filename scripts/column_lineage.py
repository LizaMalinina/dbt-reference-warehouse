"""Deterministic column-level lineage for a dbt project.

Reads target/manifest.json after `dbt compile` (or any build), parses the
compiled SQL of every model and follows each output column through CTEs, joins
and unions to the columns of the relations the model selects from. Doing this
for every model in dependency order gives, for any column, the source and seed
columns it is made of. No database is queried and nothing is inferred from
names: a column that cannot be traced is reported as unresolved.

    python scripts/column_lineage.py                  write target/column_lineage.json and docs/data-dictionary.md
    python scripts/column_lineage.py --check          fail if the dictionary is out of date or a mart column is unresolved
    python scripts/column_lineage.py --upstream fct_annual_reports.days_to_submit
    python scripts/column_lineage.py --impact business_register.annual_reports.esitatud_kpv

What "lineage" means here: the columns a value is computed from. Columns that
only decide which rows are joined or kept (join keys, filters) are not part of
a column's lineage.

Three levels are kept apart. Certain: the SQL says which columns a value is
made from. Possible: the SQL could not be analysed, but the model's
dependencies are known, so the relations it selects from are listed as
candidates to verify by hand. Unknown: nothing can be said. A candidate is
never reported as a source. The output is deterministic: the same manifest
always gives the same files.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.lineage import lineage
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "target" / "manifest.json"
LINEAGE_FILE = ROOT / "target" / "column_lineage.json"
DICTIONARY = ROOT / "docs" / "data-dictionary.md"
LEAF_TYPES = ("source", "seed")
MAX_VALUE = 60  # expressions that read no column are shown up to this length
DIALECTS = {"sqlserver": "tsql", "synapse": "tsql", "fabric": "tsql"}  # dbt adapter -> sqlglot dialect, where the names differ
# Where a column decides which rows a query returns, rather than what a value is made from.
ROW_CLAUSES = {"joins": "join", "where": "filter", "having": "filter", "qualify": "filter", "group": "group by", "order": "order by"}
LAST_IDENTIFIER = re.compile(r'(?:"((?:[^"]|"")*)"|\[([^\]]*)\]|`([^`]*)`|([^."\[\]`]+))$')


def column_free_value(expression: exp.Expression, dialect: str) -> tuple[str, bool]:
    """(text, is a literal) of an expression that reads no column."""
    inner = expression
    while isinstance(inner, (exp.Paren, exp.Cast, exp.Neg)):
        inner = inner.this
    text = " ".join(expression.sql(dialect=dialect).split())
    if len(text) > MAX_VALUE:
        text = text[:MAX_VALUE] + "…"
    return text, isinstance(inner, (exp.Literal, exp.Null, exp.Boolean))


def select_branches(scope: Scope) -> list[Scope]:
    """The SELECTs a scope is made of: itself, or every branch of a union, left to right."""
    if isinstance(scope.expression, exp.Select):
        return [scope]
    return [branch for part in scope.set_operation_scopes for branch in select_branches(part)]


def short(uid: str) -> str:
    """'model.project.fct_x' -> 'fct_x'; 'source.project.src.table' -> 'src.table'."""
    return uid.split(".", 2)[2]


class Project:
    """The relations of one dbt project and the columns each one exposes."""

    def __init__(self, manifest: dict, root: Path = ROOT, dialect: str | None = None):
        self.root = root
        self.name = manifest["metadata"]["project_name"]
        adapter = manifest["metadata"].get("adapter_type") or "duckdb"
        self.dialect = dialect or DIALECTS.get(adapter, adapter)
        nodes = {
            uid: node
            for uid, node in {**manifest["nodes"], **manifest["sources"]}.items()
            if node["package_name"] == self.name and node["resource_type"] in ("model", "seed", "snapshot", "source")
        }
        self.nodes = nodes
        self.by_relation: dict[tuple[str, str, str], str] = {}
        for uid in sorted(nodes):
            key = self._relation(nodes[uid])
            if key in self.by_relation:  # two nodes for one table: any answer would be a guess
                raise SystemExit(f"{short(uid)} and {short(self.by_relation[key])} are both the relation {'.'.join(key)}")
            self.by_relation[key] = uid
        self.uncompiled = sorted(short(uid) for uid, node in nodes.items()
                                 if node["resource_type"] in ("model", "snapshot") and not node.get("compiled_code"))
        self._memo: dict[tuple, object] = {}
        self.columns: dict[str, list[str]] = {}
        # row_uses[node] = {(parent uid, column, clause)}: columns the node uses to join, filter, group or order rows
        self.row_uses: dict[str, set[tuple[str, str, str]]] = {}
        self.row_uses_unknown: set[str] = set()  # nodes whose SQL was read but whose row uses could not be worked out
        # direct[node][column] = {"kind": ..., "from": [(parent uid, column)], "note": ...}
        self.direct: dict[str, dict[str, dict]] = {}
        for uid in self._ordered():
            self._trace(uid)

    # ---- structure
    @staticmethod
    def _table_name(node: dict) -> str:
        return node.get("identifier") or node.get("alias") or node["name"]

    @classmethod
    def _relation(cls, node: dict) -> tuple[str, str, str]:
        return (node.get("database") or "").lower(), node["schema"].lower(), cls._table_name(node).lower()

    def _relation_of(self, table: exp.Table) -> str | None:
        """The node a table in the SQL refers to. Without a database in the SQL, schema and name must be unique."""
        key = (table.catalog.lower(), table.db.lower(), table.name.lower())
        if table.catalog:
            return self.by_relation.get(key)
        matches = [uid for relation, uid in self.by_relation.items() if relation[1:] == key[1:]]
        return matches[0] if len(matches) == 1 else None

    def _parents(self, uid: str) -> list[str]:
        """What the node selects from. An ephemeral model is inlined by dbt, so its own parents take its place."""
        found: list[str] = []
        for parent in self.nodes[uid].get("depends_on", {}).get("nodes", []):
            if parent not in self.nodes:
                continue
            ephemeral = (self.nodes[parent].get("config") or {}).get("materialized") == "ephemeral"
            found += [p for p in (self._parents(parent) if ephemeral else [parent]) if p not in found]
        return found

    def _ordered(self) -> list[str]:
        done: list[str] = []
        seen: set[str] = set()

        def visit(uid: str) -> None:
            if uid in seen:
                return
            seen.add(uid)
            for parent in sorted(self._parents(uid)):
                visit(parent)
            done.append(uid)

        for uid in sorted(self.nodes):
            visit(uid)
        return done

    def _schema(self, uid: str) -> dict:
        """Columns of everything the node may select from, in the nested form sqlglot expects."""
        schema: dict = {}
        for other in [*self._parents(uid), uid]:
            node = self.nodes[other]
            cols = self.columns.get(other) or list(node.get("columns", {}))
            if not cols:  # nothing known about this relation's columns: leave it out rather than declare it empty
                continue
            schema.setdefault(node["database"], {}).setdefault(node["schema"], {})[self._table_name(node)] = {c: "text" for c in cols}
        return schema

    # ---- tracing
    def _trace(self, uid: str) -> None:
        node = self.nodes[uid]
        kind = node["resource_type"]
        if kind == "source":
            self.columns[uid] = list(node.get("columns", {}))
            self.direct[uid] = {c: {"kind": "source", "from": []} for c in self.columns[uid]}
        elif kind == "seed":
            path = self.root / node["original_file_path"]
            if path.exists():
                delimiter = (node.get("config") or {}).get("delimiter") or ","
                with path.open(encoding="utf-8-sig", newline="") as handle:  # dbt ignores a byte order mark too
                    header = next(csv.reader(handle, delimiter=delimiter), [])
            else:
                header = list(node.get("columns", {}))
            self.columns[uid] = header
            self.direct[uid] = {c: {"kind": "seed", "from": []} for c in header}
        else:
            self._trace_sql(uid)
            if kind == "snapshot":
                self._add_snapshot_columns(uid)

    def _trace_sql(self, uid: str) -> None:
        node = self.nodes[uid]
        sql = node.get("compiled_code")
        declared = list(node.get("columns", {}))
        if not sql:
            self._unresolved(uid, declared, "no compiled SQL in the manifest: run `dbt compile` first")
            return
        schema = self._schema(uid)
        try:
            tree = qualify(sqlglot.parse_one(sql, read=self.dialect), schema=schema, dialect=self.dialect)
            outputs = tree.named_selects
        except Exception as error:  # the model's SQL could not be analysed
            self._unresolved(uid, declared, self._why_not(sql, error))
            return
        self.columns[uid] = list(dict.fromkeys(outputs))
        self.direct[uid] = {}
        try:
            self.row_uses[uid] = self._row_uses(uid, tree)
        except Exception:  # say that it is not known, rather than report no uses
            self.row_uses_unknown.add(uid)
        for column in self.columns[uid]:
            if outputs.count(column) > 1:  # the database would rename all but one of them
                self.direct[uid][column] = {"kind": "unresolved", "from": [], "note": f"the model outputs {outputs.count(column)} columns named {column}"}
                continue
            try:
                self.direct[uid][column] = self._trace_column(uid, column, sql, schema)
            except Exception as error:
                self.direct[uid][column] = {"kind": "unresolved", "from": [], "note": f"{type(error).__name__}: {str(error)[:120]}"}

    def _trace_column(self, uid: str, column: str, sql: str, schema: dict) -> dict:
        root = lineage(column, sql, schema=schema, dialect=self.dialect)
        parents: set[tuple[str, str]] = set()
        values: set[tuple[str, bool]] = set()  # expressions that read no column and reach the output unchanged
        problems: set[str] = set()
        seen = {"computed": False, "own_table": False}

        def follow(step, unchanged: bool) -> None:
            """`unchanged`: every step from the output down to this one only passed the value on."""
            source = step.source
            if isinstance(source, exp.Table) and not source.name:  # a table function such as range(): it makes rows
                values.add((f"rows of {column_free_value(source.this, self.dialect)[0]}", False))
            elif isinstance(source, exp.Table):  # reached a relation the model selects from
                parent = self._relation_of(source)
                name = self._spelling(parent, step.name) if parent else None
                if parent is None:
                    problems.add(f"selects from a relation that is not in the project: {source.sql(dialect=self.dialect)}")
                elif parent == uid:
                    seen["own_table"] = True  # an incremental model reading what it loaded before
                elif name is None:
                    problems.add(f"{short(parent)} has no column {step.name.split('.')[-1]}")
                else:
                    parents.add((parent, name))
            elif isinstance(source, exp.Values) and not step.downstream:
                values.add(("a VALUES list", False))
            else:
                expression = step.expression.unalias() if isinstance(step.expression, exp.Alias) else step.expression
                if not isinstance(expression, (exp.Column, exp.Table)):
                    if expression.find(exp.Column) is not None:
                        seen["computed"], unchanged = True, False
                    elif not step.downstream and unchanged:
                        values.add(column_free_value(expression, self.dialect))
                    # otherwise: a literal inside a computation, which is part of that computation
                for below in step.downstream:
                    follow(below, unchanged)

        follow(root, True)
        if problems:
            return {"kind": "unresolved", "from": sorted(parents), "note": "; ".join(sorted(problems))}
        if seen["own_table"] and not parents:
            return {"kind": "unresolved", "from": [], "note": "read only from the model's own table, that is from what it loaded before"}
        entry: dict = {"from": sorted(parents), "values": sorted(values)}
        if seen["own_table"]:
            entry["note"] = "also reads the value the model loaded before"
        if not parents:  # computed inside this model without reading a column of any relation
            literal_only = values and all(literal for _text, literal in values) and not seen["computed"]
            return {"kind": "constant" if literal_only else "generated", **entry}
        if seen["computed"]:
            return {"kind": "derived", **entry}
        same_name = all(col.lower() == column.lower() for _parent, col in parents)
        return {"kind": "copied" if same_name else "renamed", **entry}

    def _row_uses(self, uid: str, tree: exp.Expression) -> set[tuple[str, str, str]]:
        """Columns of other relations that a query uses to join, filter, group or order its rows.

        A column named in such a clause is followed through the CTEs and subqueries
        of the same query down to the relations it selects from.
        """

        def base_columns(scope: Scope, column: exp.Column, seen: frozenset = frozenset()) -> set[tuple[str, str]]:
            source = scope.sources.get(column.table)
            if isinstance(source, exp.Table):
                parent = self._relation_of(source)
                name = self._spelling(parent, column.name) if parent and parent != uid else None
                return {(parent, name)} if name else set()
            if not isinstance(source, Scope) or (id(source), column.name) in seen:
                return set()
            seen = seen | {(id(source), column.name)}
            found: set[tuple[str, str]] = set()
            branches = select_branches(source)
            if not branches:
                return set()
            position = next((i for i, n in enumerate(branches[0].expression.named_selects) if n.lower() == column.name.lower()), None)
            for branch in branches:  # the branches of a union line up by position
                selects = branch.expression.selects
                if position is not None and position < len(selects):
                    for inner in selects[position].find_all(exp.Column):
                        found |= base_columns(branch, inner, seen)
            return found

        uses: set[tuple[str, str, str]] = set()
        for scope in traverse_scope(tree):
            for column in scope.columns:
                node = column
                while node.parent is not None and node.parent is not scope.expression:
                    node = node.parent
                clause = ROW_CLAUSES.get(node.arg_key or "")
                if clause:
                    uses |= {(parent, name, clause) for parent, name in base_columns(scope, column)}
        return uses

    def _spelling(self, parent: str, name: str) -> str | None:
        """A column of `parent` as the project spells it; None if it has no such column.

        The SQL tracer lower-cases names and keeps quotes; unquoted names are matched without case.
        """
        match = LAST_IDENTIFIER.search(name)
        quoted = next((part for part in match.groups()[:3] if part is not None), None) if match else None
        wanted = quoted if quoted is not None else (match.group(4) if match else name)
        known = self.columns.get(parent) or []
        if not known or wanted in known:
            return wanted
        same = [c for c in known if c.lower() == wanted.lower()]
        return same[0] if len(same) == 1 else None

    def _why_not(self, sql: str, error: Exception) -> str:
        """The most useful reason a model could not be analysed."""
        detail = " ".join(str(error).split())[:120]
        try:
            tables = [t for t in sqlglot.parse_one(sql, read=self.dialect).find_all(exp.Table) if t.db]
        except Exception:
            return f"SQL could not be parsed ({type(error).__name__}: {detail})"
        outside = sorted({t.sql(dialect=self.dialect) for t in tables if self._relation_of(t) is None})
        if outside:
            return f"selects from a relation that is not in the project: {', '.join(outside)}"
        return f"SQL could not be analysed ({type(error).__name__}: {detail})"

    def _add_snapshot_columns(self, uid: str) -> None:
        """The columns dbt adds to a snapshot, made from the key and timestamp columns its configuration names."""
        config = self.nodes[uid].get("config", {})
        renamed = config.get("snapshot_meta_column_names") or {}
        own = {c.lower(): c for c in self.columns[uid]}
        keys = config.get("unique_key") or []
        keys = [keys] if isinstance(keys, str) else list(keys)
        updated_at = config.get("updated_at")
        missing = sorted(n for n in [*keys, updated_at] if n and n.lower() not in own)
        time_cols = [(uid, own[updated_at.lower()])] if updated_at and not missing else []
        key_cols = [(uid, own[k.lower()]) for k in keys] if not missing else []
        added = {"dbt_scd_id": key_cols + time_cols, "dbt_updated_at": time_cols, "dbt_valid_from": time_cols, "dbt_valid_to": time_cols}
        if config.get("hard_deletes") == "new_record":
            added["dbt_is_deleted"] = []
        for default_name, parents in added.items():
            column = renamed.get(default_name) or default_name  # dbt writes None for a name that is not changed
            if column not in self.direct[uid]:
                self.columns[uid].append(column)
            if missing:
                entry = {"kind": "unresolved", "from": [], "note": f"the snapshot is configured with {', '.join(missing)}, which its query does not select"}
            elif parents:
                entry = {"kind": "derived", "from": sorted(parents), "values": [], "note": "added by the snapshot"}
            else:  # no timestamp column configured: dbt uses the time of the run
                entry = {"kind": "generated", "from": [], "values": [("set by the snapshot when it runs", False)], "note": "added by the snapshot"}
            self.direct[uid][column] = entry

    def _unresolved(self, uid: str, columns: list[str], reason: str) -> None:
        """Nothing certain can be said about the model's columns. What it selects from is still known."""
        candidates = sorted(short(parent) for parent in self._parents(uid))
        note = reason
        if candidates:
            note += f"; made from columns of {', '.join(candidates)}, which ones is not known: verify manually"
        self.columns[uid] = columns
        self.direct[uid] = {c: {"kind": "unresolved", "from": [], "possible_relations": candidates, "note": note} for c in columns}

    # ---- questions
    def _remember(self, question: str, uid: str, column: str, compute, while_computing):
        """Each question is answered once per column. A column that depends on itself gets `while_computing`."""
        key = (question, uid, column)
        if key not in self._memo:
            self._memo[key] = while_computing
            self._memo[key] = compute()
        return self._memo[key]

    def sources_of(self, uid: str, column: str) -> set[tuple[str, str]]:
        """Every source or seed column a column is computed from, however many models away."""
        if self.nodes[uid]["resource_type"] in LEAF_TYPES:
            return {(uid, column)}
        parents = self.direct.get(uid, {}).get(column, {}).get("from", [])
        return self._remember("sources", uid, column, lambda: set().union(*(self.sources_of(p, c) for p, c in parents)), set())

    def values_of(self, uid: str, column: str) -> set[tuple[str, bool]]:
        """(text, is a literal) of the column-free values that reach a column unchanged.

        A value is followed only through steps that pass it on. Once a column is computed
        from another, the literals that went into that other column are no longer its values.
        """
        entry = self.direct.get(uid, {}).get(column, {})
        own = {tuple(value) for value in entry.get("values", [])}
        if entry.get("kind") not in ("copied", "renamed"):
            return own
        return self._remember("values", uid, column, lambda: own.union(*(self.values_of(p, c) for p, c in entry["from"])), own)

    def constants_of(self, uid: str, column: str) -> set[str]:
        """Literals that reach a column unchanged, for example the row of an unknown member added by a union."""
        return {text for text, literal in self.values_of(uid, column) if literal}

    def expressions_of(self, uid: str, column: str) -> set[str]:
        """Column-free expressions that are not literals and reach a column unchanged."""
        return {text for text, literal in self.values_of(uid, column) if not literal}

    def is_resolved(self, uid: str, column: str) -> bool:
        """False when the column, or anything it is computed from, could not be traced."""
        entry = self.direct.get(uid, {}).get(column)
        if entry is None or entry["kind"] == "unresolved":
            return False
        return self._remember("resolved", uid, column, lambda: all(self.is_resolved(p, c) for p, c in entry["from"]), False)

    def overall_kind(self, uid: str, column: str) -> str:
        """How a column relates to its source columns across all models in between."""
        if not self.is_resolved(uid, column):
            return "unresolved"
        kinds: set[str] = set()
        todo, seen = [(uid, column)], set()
        while todo:
            current = todo.pop()
            if current in seen:
                continue
            seen.add(current)
            entry = self.direct.get(current[0], {}).get(current[1], {"kind": "unresolved", "from": []})
            kinds.add(entry["kind"])
            todo += entry["from"]
        sources = self.sources_of(uid, column)
        if not sources:
            # A literal is a constant and its value can be shown. A value computed without reading any
            # column (a date spine, a row number) is generated: naming the literals inside it would mislead.
            return "generated" if kinds & {"derived", "generated"} else "constant"
        if "derived" in kinds or len(sources) > 1:
            return "derived"
        return "copied" if next(iter(sources))[1].lower() == column.lower() else "renamed"

    def ancestors(self, uid: str) -> set[str]:
        return self._remember("ancestors", uid, "", lambda: set(self._parents(uid)).union(*(self.ancestors(p) for p in self._parents(uid))), set())

    def untraced_below(self, uid: str) -> list[tuple[str, str]]:
        """Columns that could not be traced, in relations that select from `uid` directly or through others.

        Any of them may depend on a column of `uid`: the lineage cannot say.
        """
        return sorted((node, column) for node, columns in self.direct.items() if uid in self.ancestors(node)
                      for column, entry in columns.items() if entry["kind"] == "unresolved")

    def used_for_rows(self, uid: str, column: str) -> list[tuple[str, str, str]]:
        """Models whose rows depend on a column without any of their values being computed from it alone.

        Returns (model, clause, the column the model names there). The column is followed downstream
        first, so a join on a renamed copy of a source column is a use of the source column.
        """
        reached = {(uid, column), *self.impact_of(uid, column)}
        return sorted({(node, clause, f"{short(parent)}.{name}") for node, uses in self.row_uses.items()
                       for parent, name, clause in uses if (parent, name) in reached})

    def impact_of(self, uid: str, column: str) -> list[tuple[str, str]]:
        """Every column downstream of a column."""
        hit: set[tuple[str, str]] = set()
        frontier = {(uid, column.lower())}
        while frontier:
            nxt = set()
            for node, columns in self.direct.items():
                for name, entry in columns.items():
                    if (node, name) not in hit and any((p, c.lower()) in frontier for p, c in entry["from"]):
                        hit.add((node, name))
                        nxt.add((node, name.lower()))
            frontier = nxt
        return sorted(hit)

    def find(self, text: str) -> tuple[str, str]:
        """'fct_x.col' or 'source_name.table.col' -> (unique id, column as the project spells it)."""
        relation, _dot, column = text.rpartition(".")
        if not relation:
            raise SystemExit(f"write the column as RELATION.COLUMN, for example fct_orders.amount; got {text}")
        for uid in self.nodes:
            if short(uid).lower() == relation.lower():
                match = next((c for c in self.columns.get(uid, []) if c.lower() == column.lower()), None)
                if match is None:
                    raise SystemExit(f"{relation} has no column {column}; it has: {', '.join(self.columns.get(uid, []))}")
                return uid, match
        raise SystemExit(f"no model, seed, snapshot or source table named {relation}")

    # ---- outputs
    def as_json(self) -> dict:
        out = {}
        for uid in sorted(self.nodes):
            out[short(uid)] = {
                "type": self.nodes[uid]["resource_type"],
                "row_uses": [{"column": f"{short(parent)}.{name}", "clause": clause} for parent, name, clause in sorted(self.row_uses.get(uid, ()))],
                "columns": {
                    column: {
                        "kind": self.overall_kind(uid, column),
                        "step": entry["kind"],
                        "from": [f"{short(p)}.{c}" for p, c in entry["from"]],
                        "sources": sorted(f"{short(p)}.{c}" for p, c in self.sources_of(uid, column)),
                        "constants": [] if self.overall_kind(uid, column) == "generated" else sorted(self.constants_of(uid, column)),
                        "expressions": sorted(self.expressions_of(uid, column)),
                        **({"possible_relations": entry["possible_relations"]} if entry.get("possible_relations") else {}),
                        **({"note": entry["note"]} if entry.get("note") else {}),
                    }
                    for column, entry in self.direct.get(uid, {}).items()
                },
            }
        return out

    def marts(self) -> list[str]:
        return sorted(uid for uid, node in self.nodes.items() if node["resource_type"] == "model" and "marts" in Path(node["original_file_path"]).parts)

    def unresolved_in_marts(self) -> list[str]:
        """Mart columns that are not traced. A mart with no columns at all counts: nothing is known about it."""
        found = [f"{short(uid)}.{column}" for uid in self.marts() for column in self.columns.get(uid, []) if not self.is_resolved(uid, column)]
        return found + [f"{short(uid)}.* (no columns could be read from the model)" for uid in self.marts() if not self.columns.get(uid)]

    def dictionary(self) -> str:
        """The data dictionary of the marts as Markdown."""
        lines = [
            "# Data dictionary",
            "",
            "Generated by `scripts/column_lineage.py` from the compiled SQL and the model descriptions.",
            "Do not edit: `python run.py lineage` rewrites it and `python run.py check` fails when it is out of date.",
            "",
            "\"Made from\" lists the source and seed columns a value is computed from, traced through every",
            "model in between. Join keys and filters are not listed. Kinds: *copied* (one source column, same",
            "name), *renamed* (one source column, new name), *derived* (computed, or from several columns),",
            "*constant* (a literal; the value is shown), *generated* (computed without reading any column's value).",
            "A literal that reaches a column unchanged, such as the row of an unknown member, is listed after",
            "the source columns; a literal inside a computation is part of that computation and is not listed.",
            "",
        ]
        for uid in self.marts():
            node = self.nodes[uid]
            lines += [f"## {node['name']}", "", " ".join((node.get("description") or "").split()), ""]
            lines += ["| Column | Type | Kind | Made from | Description |", "|---|---|---|---|---|"]
            for column in self.columns.get(uid, []):
                declared = node.get("columns", {}).get(column, {})
                kind = self.overall_kind(uid, column)
                made_from = ", ".join(f"`{short(p)}.{c}`" for p, c in sorted(self.sources_of(uid, column)))
                fixed = [f"the constant `{text}`" for text in sorted(self.constants_of(uid, column))]
                fixed += [f"the value of `{text}`" for text in sorted(self.expressions_of(uid, column))]
                candidates = self.direct[uid][column].get("possible_relations")
                if candidates:  # never shown as a source: only where to look
                    made_from = "not traced; selects from " + ", ".join(f"`{name}`" for name in candidates) + " (verify manually)"
                elif kind == "unresolved":
                    made_from = "not traced"
                elif kind == "generated":
                    made_from = "generated; no column value is read"
                elif made_from:  # for example the row of the unknown member, added by a union
                    made_from += "".join(f"; also {item}" for item in fixed)
                else:
                    made_from = "; ".join(fixed) or "none"
                cells = [f"`{column}`", declared.get("data_type") or "", kind, made_from, declared.get("description") or ""]
                lines.append("| " + " | ".join(" ".join(cell.split()).replace("\\|", "|").replace("|", "\\|") for cell in cells) + " |")
            lines.append("")
        return "\n".join(lines)


def load(manifest_path: Path = MANIFEST) -> Project:
    if not manifest_path.exists():
        raise SystemExit(f"{manifest_path} not found: run `dbt compile` or `python run.py build` first")
    return Project(json.loads(manifest_path.read_text(encoding="utf-8")))


def main() -> int:
    parser = argparse.ArgumentParser(description="Column-level lineage from compiled dbt SQL.")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--check", action="store_true", help="fail if the data dictionary is out of date or a mart column is unresolved")
    parser.add_argument("--upstream", metavar="MODEL.COLUMN", help="show what a column is made from")
    parser.add_argument("--impact", metavar="RELATION.COLUMN", help="show every column that depends on a column")
    args = parser.parse_args()
    project = load(args.manifest)
    if project.uncompiled:  # a manifest written by a partial dbt run holds the SQL of only some models
        print(f"{len(project.uncompiled)} model(s) have no compiled SQL in the manifest, for example {project.uncompiled[0]}: "
              "run `python run.py lineage`, or `dbt compile` first")
        return 2

    if args.upstream:
        uid, column = project.find(args.upstream)
        entry = project.direct[uid][column]
        kind = project.overall_kind(uid, column)
        print(f"{short(uid)}.{column}: {kind}")
        for parent, parent_column in entry["from"]:
            print(f"  directly from {short(parent)}.{parent_column}")
        for parent, parent_column in sorted(project.sources_of(uid, column)):
            print(f"  source column  {short(parent)}.{parent_column}")
        if kind != "generated":
            for value in sorted(project.constants_of(uid, column)):
                print(f"  constant       {value}")
            for value in sorted(project.expressions_of(uid, column)):
                print(f"  value of       {value}")
        if entry.get("note"):
            print(f"  note           {entry['note']}")
    if args.impact:
        uid, column = project.find(args.impact)
        hits = project.impact_of(uid, column)
        print(f"{len(hits)} column(s) are computed from {short(uid)}.{column}:")
        for node, name in hits:
            print(f"  {short(node)}.{name}")
        untraced = project.untraced_below(uid)
        if untraced:
            print(f"{len(untraced)} more could not be traced and may depend on it (verify manually):")
            for node, name in untraced:
                print(f"  {short(node)}.{name}")
        users = project.used_for_rows(uid, column)
        print(f"{len({node for node, _clause, _via in users})} model(s) use it to join, filter, group or order their rows (this is not lineage):")
        for node, clause, via in users:
            print(f"  {short(node)}: {clause} on {via}")
        unknown = sorted(short(node) for node in project.row_uses_unknown if uid in project.ancestors(node))
        if unknown:
            print(f"Row uses could not be worked out for: {', '.join(unknown)} (verify manually)")
    if args.upstream or args.impact:
        return 0

    unresolved = project.unresolved_in_marts()
    text = project.dictionary()
    if args.check:
        problems = [f"unresolved column lineage: {name}" for name in unresolved]
        current = DICTIONARY.read_text(encoding="utf-8") if DICTIONARY.exists() else ""
        if current != text:
            problems.append(f"{DICTIONARY.relative_to(ROOT).as_posix()} is out of date: run `python run.py lineage` and commit the result")
        for problem in problems:
            print(problem)
        if not problems:
            traced = sum(len(project.columns.get(uid, [])) for uid in project.marts())
            print(f"column lineage check passed: {traced} mart columns traced, data dictionary is current")
        return 1 if problems else 0

    LINEAGE_FILE.write_text(json.dumps(project.as_json(), indent=1) + "\n", encoding="utf-8", newline="\n")
    DICTIONARY.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {LINEAGE_FILE.relative_to(ROOT).as_posix()} and {DICTIONARY.relative_to(ROOT).as_posix()}")
    for name in unresolved:
        print(f"unresolved: {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
