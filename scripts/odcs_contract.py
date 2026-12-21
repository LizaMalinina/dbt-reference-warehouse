"""Generate an ODCS data contract for the marts.

Writes contracts/<project>.odcs.yaml in the Open Data Contract Standard,
version 3.2.0 (https://github.com/bitol-io/open-data-contract-standard). The
contract is built only from what the dbt project already states:

  schema, types, descriptions   model contracts and column descriptions
  keys and required columns     meta.primary_key with unique / not_null tests on that column, not_null tests
  quality rules                 not_null, unique and accepted_values tests with severity error
  relationships                 relationships tests between marts
  lineage per column            scripts/column_lineage.py: source objects, kind, source columns, constants

Nothing is added that the project does not say. The file is validated against
the JSON schema of the standard, a copy of which is kept in scripts/odcs/.

    python scripts/odcs_contract.py            write the contract
    python scripts/odcs_contract.py --check    fail if it is out of date or does not validate
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml
from jsonschema import Draft201909Validator

from check_standards import declared_primary_key
from column_lineage import MANIFEST, ROOT, Project, short

ODCS_VERSION = "v3.2.0"
SCHEMA_FILE = ROOT / "scripts" / "odcs" / f"odcs-json-schema-{ODCS_VERSION}.json"
GRAIN = re.compile(r"grain:\s*(one row per[^.]*)", re.IGNORECASE)
LOGICAL_TYPES = [  # physical type prefix -> ODCS logical type; the first match wins
    ("varchar", "string"), ("char", "string"), ("text", "string"), ("string", "string"),
    ("bigint", "integer"), ("smallint", "integer"), ("int", "integer"),
    ("numeric", "number"), ("decimal", "number"), ("double", "number"), ("float", "number"), ("real", "number"),
    ("timestamp", "timestamp"), ("datetime", "timestamp"), ("date", "date"), ("time", "time"),
    ("bool", "boolean"), ("bit", "boolean"),
]


def logical_type(physical: str | None) -> str | None:
    name = (physical or "").lower()
    return next((logical for prefix, logical in LOGICAL_TYPES if name.startswith(prefix)), None)


def one_line(text: str | None) -> str:
    return " ".join((text or "").split())


def column_tests(manifest: dict, project: str) -> dict[tuple[str, str], list[dict]]:
    """Generic tests with severity error, by (model unique id, column)."""
    found: dict[tuple[str, str], list[dict]] = {}
    for uid in sorted(manifest["nodes"]):
        node = manifest["nodes"][uid]
        meta = node.get("test_metadata") or {}
        if node["resource_type"] != "test" or node["package_name"] != project or not meta:
            continue
        if str((node.get("config") or {}).get("severity", "error")).lower() != "error":
            continue
        if node.get("attached_node") and node.get("column_name"):
            found.setdefault((node["attached_node"], node["column_name"]), []).append({"name": meta["name"], "kwargs": meta.get("kwargs", {})})
    return found


def build(manifest: dict, project: Project, version: str) -> dict:
    """The contract as a dictionary, in a fixed key order."""
    tests = column_tests(manifest, project.name)
    mart_names = {project.nodes[uid]["name"] for uid in project.marts()}
    return {
        "apiVersion": ODCS_VERSION,
        "kind": "DataContract",
        "id": f"{project.name}-marts".replace("_", "-"),
        "name": f"{project.name} marts",
        "version": version,
        "status": "active",
        "description": {
            "purpose": f"The marts of the dbt project {project.name}: the tables consumers may rely on.",
            "limitations": "Generated from the dbt model contracts, tests and compiled SQL. "
                           "Lineage lists the columns a value is computed from; join keys and filters are not lineage.",
        },
        "schema": [schema_object(project, uid, tests, mart_names) for uid in project.marts()],
    }


def schema_object(project: Project, uid: str, tests: dict, mart_names: set[str]) -> dict:
    node = project.nodes[uid]
    description = one_line(node.get("description"))
    entry = {"name": node["name"], "physicalName": node.get("alias") or node["name"], "physicalType": "table", "description": description}
    grain = GRAIN.search(description)
    if grain:
        entry["dataGranularityDescription"] = grain.group(1).strip()
    primary_key = declared_primary_key(node)
    entry["properties"] = [
        schema_property(project, uid, column, tests.get((uid, column), []), is_key=column == primary_key, mart_names=mart_names)
        for column in project.columns.get(uid, [])
    ]
    return entry


def schema_property(project: Project, uid: str, column: str, tests: list[dict], is_key: bool, mart_names: set[str]) -> dict:
    declared = project.nodes[uid].get("columns", {}).get(column, {})
    tested = {t["name"] for t in tests}
    item: dict = {"name": column}
    if logical_type(declared.get("data_type")):
        item["logicalType"] = logical_type(declared.get("data_type"))
    if declared.get("data_type"):
        item["physicalType"] = declared["data_type"]
    if one_line(declared.get("description")):
        item["description"] = one_line(declared.get("description"))
    if is_key and {"unique", "not_null"} <= tested:  # the model names this column as its key, and the tests prove it
        item["primaryKey"] = True
        item["primaryKeyPosition"] = 1
    if "not_null" in tested:
        item["required"] = True
    if "unique" in tested:
        item["unique"] = True
    item.update(lineage_fields(project, uid, column))
    relationships = foreign_keys(tests, mart_names)
    if relationships:
        item["relationships"] = relationships
    quality = quality_rules(tests)
    if quality:
        item["quality"] = quality
    return item


def lineage_fields(project: Project, uid: str, column: str) -> dict:
    """Only what column_lineage.py established: certain sources and constants, or the reason nothing is known."""
    kind = project.overall_kind(uid, column)
    sources = sorted(project.sources_of(uid, column)) if kind != "unresolved" else []
    constants = sorted(project.constants_of(uid, column)) if kind not in ("generated", "unresolved") else []
    fields: dict = {}
    if sources:
        fields["transformSourceObjects"] = sorted({short(parent) for parent, _column in sources})
    fields["transformDescription"] = describe(kind, sources, constants, project.direct[uid][column])
    custom = [{"property": "lineageKind", "value": kind}]
    if sources:
        custom.append({"property": "sourceColumns", "value": [f"{short(p)}.{c}" for p, c in sources]})
    if constants:
        custom.append({"property": "constantValues", "value": constants})
    fields["customProperties"] = custom
    return fields


def foreign_keys(tests: list[dict], mart_names: set[str]) -> list[dict]:
    """relationships tests that point at another table of this contract."""
    found = []
    for t in tests:
        target = re.sub(r"^ref\(['\"]|['\"]\)$", "", str(t["kwargs"].get("to", "")))
        if t["name"] == "relationships" and target in mart_names and t["kwargs"].get("field"):
            found.append({"type": "foreignKey", "to": f"{target}.{t['kwargs']['field']}"})
    return found


def describe(kind: str, sources: list, constants: list[str], entry: dict) -> str:
    names = ", ".join(f"{short(p)}.{c}" for p, c in sources)
    also = f"; also the constant {', '.join(constants)}" if constants and sources else ""
    if kind == "unresolved":
        return one_line(f"Not traced. {entry.get('note', '')}")
    if kind == "generated":
        return "Generated; reads no source column."
    if kind == "constant":
        return f"The constant {', '.join(constants)}." if constants else "A constant."
    return {"copied": "Copied from", "renamed": "Renamed from", "derived": "Derived from"}[kind] + f" {names}{also}."


def quality_rules(tests: list[dict]) -> list[dict]:
    rules = []
    for t in tests:
        if t["name"] == "not_null":
            rules.append({"type": "library", "metric": "nullValues", "mustBe": 0, "dimension": "completeness"})
        elif t["name"] == "unique":
            rules.append({"type": "library", "metric": "duplicateValues", "mustBe": 0, "dimension": "uniqueness"})
        elif t["name"] == "accepted_values" and t["kwargs"].get("values"):
            rules.append({"type": "library", "metric": "invalidValues", "mustBe": 0, "dimension": "conformity",
                          "arguments": {"validValues": list(t["kwargs"]["values"])}})
    return rules


def render(contract: dict) -> str:
    header = (f"# Generated by scripts/odcs_contract.py from the dbt project. Do not edit:\n"
              f"# `python run.py lineage` rewrites it and `python run.py check` fails when it is out of date.\n")
    return header + yaml.safe_dump(contract, sort_keys=False, allow_unicode=True, width=110)


def validation_errors(contract: dict) -> list[str]:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    errors = sorted(Draft201909Validator(schema).iter_errors(contract), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message[:160]}" for e in errors]


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the ODCS data contract of the marts.")
    parser.add_argument("--check", action="store_true", help="fail if the contract is out of date or does not validate")
    args = parser.parse_args()
    if not MANIFEST.exists():
        print(f"{MANIFEST} not found: run `dbt compile` or `python run.py build` first")
        return 2
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    project = Project(manifest)
    if project.uncompiled:  # a manifest written by a partial dbt run holds the SQL of only some models
        print(f"{len(project.uncompiled)} model(s) have no compiled SQL in the manifest: run `python run.py lineage`, or `dbt compile` first")
        return 2
    version = str(yaml.safe_load((ROOT / "dbt_project.yml").read_text(encoding="utf-8")).get("version", "0.0.0"))
    contract = build(manifest, project, version)
    target = ROOT / "contracts" / f"{project.name}.odcs.yaml"
    text = render(contract)
    errors = validation_errors(contract)
    for error in errors:
        print(f"not valid ODCS {ODCS_VERSION}: {error}")
    if args.check:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current != text:
            print(f"{target.relative_to(ROOT).as_posix()} is out of date: run `python run.py lineage` and commit the result")
        if not errors and current == text:
            columns = sum(len(o["properties"]) for o in contract["schema"])
            print(f"ODCS contract check passed: {len(contract['schema'])} tables, {columns} columns, valid {ODCS_VERSION}, file is current")
        return 1 if errors or current != text else 0
    target.parent.mkdir(exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {target.relative_to(ROOT).as_posix()}" + ("" if not errors else f" ({len(errors)} validation error(s))"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
