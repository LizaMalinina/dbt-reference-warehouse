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
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.lineage import lineage
from sqlglot.optimizer.qualify import qualify

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "target" / "manifest.json"
LINEAGE_FILE = ROOT / "target" / "column_lineage.json"
DICTIONARY = ROOT / "docs" / "data-dictionary.md"
LEAF_TYPES = ("source", "seed")
MAX_CONSTANT = 80  # constant expressions are shown up to this length


def short(uid: str) -> str:
    """'model.project.fct_x' -> 'fct_x'; 'source.project.src.table' -> 'src.table'."""
    return uid.split(".", 2)[2]


class Project:
    """The relations of one dbt project and the columns each one exposes."""

    def __init__(self, manifest: dict, root: Path = ROOT, dialect: str | None = None):
        self.root = root
        self.name = manifest["metadata"]["project_name"]
        self.dialect = dialect or manifest["metadata"].get("adapter_type") or "duckdb"
        nodes = {
            uid: node
            for uid, node in {**manifest["nodes"], **manifest["sources"]}.items()
            if node["package_name"] == self.name and node["resource_type"] in ("model", "seed", "snapshot", "source")
        }
        self.nodes = nodes
        self.by_relation = {self._relation(node): uid for uid, node in nodes.items()}
        self.columns: dict[str, list[str]] = {}
        # direct[node][column] = {"kind": ..., "from": [(parent uid, column)], "note": ...}
        self.direct: dict[str, dict[str, dict]] = {}
        for uid in self._ordered():
            self._trace(uid)

    # ---- structure
    @staticmethod
    def _relation(node: dict) -> tuple[str, str]:
        name = node.get("identifier") or node.get("alias") or node["name"]
        return node["schema"].lower(), name.lower()

    def _parents(self, uid: str) -> list[str]:
        return [p for p in self.nodes[uid].get("depends_on", {}).get("nodes", []) if p in self.nodes]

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
            name = node.get("identifier") or node.get("alias") or node["name"]
            schema.setdefault(node["database"], {}).setdefault(node["schema"], {})[name] = {c: "text" for c in cols}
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
                with path.open(encoding="utf-8", newline="") as handle:
                    header = next(csv.reader(handle), [])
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
        self.columns[uid] = outputs
        self.direct[uid] = {}
        for column in outputs:
            try:
                self.direct[uid][column] = self._trace_column(uid, column, sql, schema)
            except Exception as error:
                self.direct[uid][column] = {"kind": "unresolved", "from": [], "note": f"{type(error).__name__}: {str(error)[:120]}"}

    def _trace_column(self, uid: str, column: str, sql: str, schema: dict) -> dict:
        root = lineage(column, sql, schema=schema, dialect=self.dialect)
        parents: set[tuple[str, str]] = set()
        constants: set[str] = set()
        derived = False
        unknown: set[str] = set()
        for step in root.walk():
            if isinstance(step.source, exp.Table):  # reached a relation the model selects from
                key = (step.source.db.lower(), step.source.name.lower())
                parent = self.by_relation.get(key)
                if parent is None:
                    unknown.add(".".join(key))
                elif parent != uid:  # an incremental model reading itself is not lineage
                    parents.add((parent, step.name.split(".")[-1]))
                continue
            expression = step.expression.unalias() if isinstance(step.expression, exp.Alias) else step.expression
            if isinstance(expression, (exp.Column, exp.Table)):
                continue
            if expression.find(exp.Column) is not None:
                derived = True
            elif not step.downstream:  # an expression that reads no column: the value itself is the lineage
                constants.add(" ".join(expression.sql(dialect=self.dialect).split())[:MAX_CONSTANT])
        values = {"constants": sorted(constants)} if constants else {}
        if unknown:
            return {"kind": "unresolved", "from": sorted(parents), "note": f"selects from a relation that is not in the project: {', '.join(sorted(unknown))}"}
        if not parents:  # computed inside this model without reading any relation
            return {"kind": "generated" if derived else "constant", "from": [], **values}
        if derived:
            return {"kind": "derived", "from": sorted(parents), **values}
        same_name = all(col.lower() == column.lower() for _parent, col in parents)
        return {"kind": "copied" if same_name else "renamed", "from": sorted(parents), **values}

    def _why_not(self, sql: str, error: Exception) -> str:
        """The most useful reason a model could not be analysed."""
        try:
            tables = {(t.db.lower(), t.name.lower()) for t in sqlglot.parse_one(sql, read=self.dialect).find_all(exp.Table) if t.db}
        except Exception:
            return f"SQL could not be parsed ({type(error).__name__})"
        outside = sorted(".".join(t) for t in tables if t not in self.by_relation)
        if outside:
            return f"selects from a relation that is not in the project: {', '.join(outside)}"
        return f"SQL could not be analysed ({type(error).__name__})"

    def _add_snapshot_columns(self, uid: str) -> None:
        """The columns dbt adds to a snapshot, traced to the configured key and timestamp columns."""
        config = self.nodes[uid].get("config", {})
        source = next((p for p in self._parents(uid)), None)
        updated_at = config.get("updated_at")
        keys = config.get("unique_key") or []
        keys = [keys] if isinstance(keys, str) else list(keys)
        time_cols = [(source, updated_at)] if source and updated_at else []
        added = {
            "dbt_scd_id": [(source, k) for k in keys if source] + time_cols,
            "dbt_updated_at": time_cols,
            "dbt_valid_from": time_cols,
            "dbt_valid_to": time_cols,
        }
        for column, parents in added.items():
            if column not in self.direct[uid]:
                self.columns[uid].append(column)
            self.direct[uid][column] = {"kind": "derived" if parents else "constant", "from": sorted(parents), "note": "added by the snapshot"}

    def _unresolved(self, uid: str, columns: list[str], reason: str) -> None:
        """Nothing certain can be said about the model's columns. What it selects from is still known."""
        candidates = sorted(short(parent) for parent in self._parents(uid))
        note = reason
        if candidates:
            note += f"; made from columns of {', '.join(candidates)}, which ones is not known: verify manually"
        self.columns[uid] = columns
        self.direct[uid] = {c: {"kind": "unresolved", "from": [], "possible_relations": candidates, "note": note} for c in columns}

    # ---- questions
    def sources_of(self, uid: str, column: str, _seen: frozenset = frozenset()) -> set[tuple[str, str]]:
        """Every source or seed column a column is computed from, however many models away."""
        if self.nodes[uid]["resource_type"] in LEAF_TYPES:
            return {(uid, column)}
        found: set[tuple[str, str]] = set()
        for parent, parent_column in self.direct.get(uid, {}).get(column, {}).get("from", []):
            if (parent, parent_column) not in _seen:
                found |= self.sources_of(parent, parent_column, _seen | {(uid, column)})
        return found

    def constants_of(self, uid: str, column: str, _seen: frozenset = frozenset()) -> set[str]:
        """Constant values that end up in a column: its own, and those of every column it is made from."""
        entry = self.direct.get(uid, {}).get(column, {})
        found = set(entry.get("constants", []))
        for parent, parent_column in entry.get("from", []):
            if (parent, parent_column) not in _seen:
                found |= self.constants_of(parent, parent_column, _seen | {(uid, column)})
        return found

    def is_resolved(self, uid: str, column: str, _seen: frozenset = frozenset()) -> bool:
        """False when the column, or anything it is computed from, could not be traced."""
        entry = self.direct.get(uid, {}).get(column)
        if entry is None or entry["kind"] == "unresolved":
            return False
        return all(
            self.is_resolved(parent, parent_column, _seen | {(uid, column)})
            for parent, parent_column in entry["from"]
            if (parent, parent_column) not in _seen
        )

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
                "columns": {
                    column: {
                        "kind": self.overall_kind(uid, column),
                        "step": entry["kind"],
                        "from": [f"{short(p)}.{c}" for p, c in entry["from"]],
                        "sources": sorted(f"{short(p)}.{c}" for p, c in self.sources_of(uid, column)),
                        "constants": [] if self.overall_kind(uid, column) == "generated" else sorted(self.constants_of(uid, column)),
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
        return [f"{short(uid)}.{column}" for uid in self.marts() for column in self.columns.get(uid, []) if not self.is_resolved(uid, column)]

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
            "*constant* (a literal; the value is shown), *generated* (computed without reading any column).",
            "",
        ]
        for uid in self.marts():
            node = self.nodes[uid]
            lines += [f"## {node['name']}", "", " ".join((node.get("description") or "").split()), ""]
            lines += ["| Column | Type | Kind | Made from | Description |", "|---|---|---|---|---|"]
            for column in self.columns.get(uid, []):
                declared = node.get("columns", {}).get(column, {})
                kind = self.overall_kind(uid, column)
                made_from = ", ".join(f"`{short(p)}.{c}`" for p, c in sorted(self.sources_of(uid, column))) or "none"
                constants = sorted(self.constants_of(uid, column))
                if kind == "generated":
                    made_from = "generated; reads no source column"
                elif constants and made_from == "none":
                    made_from = "the constant " + ", ".join(f"`{c}`" for c in constants)
                elif constants:  # for example the row of the unknown member, added by a union
                    made_from += "; also the constant " + ", ".join(f"`{c}`" for c in constants)
                made_from = made_from.replace("|", "\\|")
                candidates = self.direct[uid][column].get("possible_relations")
                if candidates:  # never shown as a source: only where to look
                    made_from = "not traced; selects from " + ", ".join(f"`{name}`" for name in candidates) + " (verify manually)"
                description = " ".join((declared.get("description") or "").split()).replace("|", "\\|")
                lines.append(f"| `{column}` | {declared.get('data_type') or ''} | {kind} | {made_from} | {description} |")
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

    if args.upstream:
        uid, column = project.find(args.upstream)
        entry = project.direct[uid][column]
        print(f"{short(uid)}.{column}: {project.overall_kind(uid, column)}")
        for parent, parent_column in entry["from"]:
            print(f"  directly from {short(parent)}.{parent_column}")
        for parent, parent_column in sorted(project.sources_of(uid, column)):
            print(f"  source column  {short(parent)}.{parent_column}")
        if project.overall_kind(uid, column) != "generated":
            for value in sorted(project.constants_of(uid, column)):
                print(f"  constant       {value}")
        return 0
    if args.impact:
        uid, column = project.find(args.impact)
        hits = project.impact_of(uid, column)
        print(f"{len(hits)} column(s) depend on {short(uid)}.{column}:")
        for node, name in hits:
            print(f"  {short(node)}.{name}")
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
