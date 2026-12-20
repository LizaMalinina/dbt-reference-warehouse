"""Check the project's modelling standards against the dbt manifest.

Reads target/manifest.json (written by any dbt command that parses the
project; pass --parse to run `dbt parse` first) and exits with status 1 if a
rule is broken. The rules are listed in
docs/standards.md; each breach is printed with the rule id it breaks.

These checks complement dbt-project-evaluator. They cover the rules that are
specific to this project or that the evaluator does not check.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "target" / "manifest.json"

LAYER_PREFIXES = {
    "staging": ("stg_",),
    "intermediate": ("int_",),
    "marts": ("dim_", "fct_"),
}
STAGING_NAME = re.compile(r"^stg_[a-z0-9_]+__[a-z0-9_]+$")
GRAIN = re.compile(r"grain:\s*one row per\s+\w+", re.IGNORECASE)
# What a model of each layer may be materialised as.
MATERIALISATIONS = {
    "staging": {"view"},
    "intermediate": {"view", "ephemeral"},
    "marts": {"table", "incremental"},
}
SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]*$")


def layer_of(node: dict) -> str | None:
    """Return the layer folder a model lives in (first folder under models/)."""
    parts = Path(node["original_file_path"]).parts
    return parts[1] if len(parts) > 2 and parts[0] == "models" else None


def tests_by_column(manifest: dict, project: str) -> dict[tuple[str, str], set[str]]:
    """Map (model unique_id, column) to the names of generic tests on it.

    Only tests that fail the build count: a key test with severity warn
    protects nothing.
    """
    found: dict[tuple[str, str], set[str]] = {}
    for node in manifest["nodes"].values():
        if node["resource_type"] != "test" or node["package_name"] != project:
            continue
        if str((node.get("config") or {}).get("severity", "error")).lower() != "error":
            continue
        metadata = node.get("test_metadata") or {}
        column = node.get("column_name")
        attached = node.get("attached_node")
        if metadata and column and attached:
            found.setdefault((attached, column), set()).add(metadata["name"])
    return found


def check_model(node: dict, manifest: dict, column_tests: dict) -> list[str]:
    """Return the breaches of one model."""
    breaches: list[str] = []
    name, uid, layer = node["name"], node["unique_id"], layer_of(node)
    parents = node["depends_on"]["nodes"]
    source_parents = [p for p in parents if p.startswith("source.")]
    model_parents = [p for p in parents if p.startswith("model.")]

    # N01: every model lives in a known layer folder.
    if layer not in LAYER_PREFIXES:
        return [
            f"N01 {name}: models must live in models/staging, models/intermediate "
            f"or models/marts (found {node['original_file_path']})"
        ]

    # N02: the name prefix matches the layer.
    if not name.startswith(LAYER_PREFIXES[layer]):
        expected = " or ".join(f"{prefix}*" for prefix in LAYER_PREFIXES[layer])
        breaches.append(f"N02 {name}: models in {layer}/ must be named {expected}")

    # N03: staging models are named stg_<source>__<entity>.
    if layer == "staging" and not STAGING_NAME.match(name):
        breaches.append(f"N03 {name}: staging models must be named stg_<source>__<entity>")

    # L01: only staging models read from sources or snapshots.
    raw_parents = [p for p in parents if p.startswith(("source.", "snapshot."))]
    if layer != "staging" and raw_parents:
        names = ", ".join(p.split(".", 2)[2] for p in raw_parents)
        breaches.append(
            f"L01 {name}: {layer} models must not select from a source or snapshot ({names}); "
            "read a staging model instead"
        )

    # L02: a staging model reads exactly one source table or snapshot and
    # nothing else: no model and no seed, so it cannot join.
    if layer == "staging":
        others = [p for p in parents if not p.startswith(("source.", "snapshot.", "macro."))]
        if len(raw_parents) != 1 or others:
            breaches.append(
                f"L02 {name}: a staging model must read exactly one source table "
                "or snapshot and nothing else (no model, no seed)"
            )

    # L04: dependencies point one way. Nothing below marts reads a mart, and a
    # mart does not read another mart.
    for parent in model_parents:
        parent_node = manifest["nodes"].get(parent)
        if parent_node and layer_of(parent_node) == "marts":
            breaches.append(
                f"L04 {name}: {layer} models must not select from a mart ({parent_node['name']}); "
                "share the logic in an intermediate model"
            )

    # M01: the materialisation fits the layer.
    materialised = (node.get("config") or {}).get("materialized")
    if materialised and materialised not in MATERIALISATIONS[layer]:
        allowed = " or ".join(sorted(MATERIALISATIONS[layer]))
        breaches.append(f"M01 {name}: {layer} models are materialised as {allowed}, not {materialised}")

    # L03: facts are built from intermediate models, not straight from staging.
    if layer == "marts" and name.startswith("fct_"):
        for parent in model_parents:
            parent_node = manifest["nodes"].get(parent)
            if parent_node and layer_of(parent_node) == "staging":
                breaches.append(
                    f"L03 {name}: facts must be built from intermediate models, "
                    f"not from staging ({parent_node['name']})"
                )

    # D01: every model has a description.
    if not (node.get("description") or "").strip():
        breaches.append(f"D01 {name}: model has no description")

    if layer != "marts":
        return breaches

    # C01: marts enforce a contract.
    if not node.get("contract", {}).get("enforced"):
        breaches.append(f"C01 {name}: marts must set contract.enforced = true")

    # D02 / N04: every mart column is described, typed and snake_case.
    for column_name, column in node["columns"].items():
        if not (column.get("description") or "").strip():
            breaches.append(f"D02 {name}.{column_name}: column has no description")
        if not column.get("data_type"):
            breaches.append(f"D02 {name}.{column_name}: column has no data_type")
        if not SNAKE_CASE.match(column_name):
            breaches.append(f"N04 {name}.{column_name}: column names must be snake_case")

    # D03: a fact states its grain in a fixed form.
    if name.startswith("fct_") and not GRAIN.search(node.get("description") or ""):
        breaches.append(f"D03 {name}: fact description must state the grain as 'Grain: one row per ...'")

    # K01: the first declared column is the primary key, tested unique and not_null.
    columns = list(node["columns"])
    if not columns:
        breaches.append(f"K01 {name}: no columns declared, so no primary key is tested")
        return breaches
    primary_key = columns[0]
    missing = {"unique", "not_null"} - column_tests.get((uid, primary_key), set())
    if missing:
        breaches.append(f"K01 {name}.{primary_key}: primary key needs tests {sorted(missing)}")

    # K02: in a fact, every other *_key column is a foreign key with not_null
    # and relationships tests.
    if name.startswith("fct_"):
        for column_name in columns[1:]:
            if not column_name.endswith("_key"):
                continue
            missing = {"not_null", "relationships"} - column_tests.get((uid, column_name), set())
            if missing:
                breaches.append(
                    f"K02 {name}.{column_name}: foreign key needs tests {sorted(missing)}"
                )

    return breaches


def check(manifest: dict) -> tuple[int, list[str]]:
    """Return (number of models checked, breaches)."""
    project = manifest["metadata"]["project_name"]
    column_tests = tests_by_column(manifest, project)
    models = sorted(
        (
            node
            for node in manifest["nodes"].values()
            if node["resource_type"] == "model" and node["package_name"] == project
        ),
        key=lambda node: node["name"],
    )
    breaches: list[str] = []
    for node in models:
        breaches.extend(check_model(node, manifest, column_tests))
    return len(models), breaches


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Check a dbt project's manifest against the modelling standards.")
    parser.add_argument("--parse", action="store_true", help="run `dbt parse` on this project first (used by the pre-commit hook)")
    parser.add_argument("--manifest", type=Path, default=MANIFEST, help="manifest.json to check; any dbt project's will do")
    parser.add_argument("--rules", default="", help="comma-separated rule ids or prefixes to apply, for example N,L01,L02; default all")
    args = parser.parse_args()
    if args.parse:
        # Refresh the manifest first; used by the pre-commit hook.
        from dbt.cli.main import dbtRunner

        root = str(ROOT)
        if not dbtRunner().invoke(["parse", "--project-dir", root, "--profiles-dir", root]).success:
            return 2
    if not args.manifest.exists():
        print(f"{args.manifest} not found: run `dbt parse` or `python run.py build` first")
        return 2
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    model_count, breaches = check(manifest)
    wanted = tuple(rule.strip() for rule in args.rules.split(",") if rule.strip())
    if wanted:
        breaches = [breach for breach in breaches if breach.startswith(wanted)]
    scope = f" (rules {', '.join(wanted)})" if wanted else ""
    if breaches:
        print(f"{len(breaches)} standards breach(es) in {model_count} models{scope}:")
        for breach in breaches:
            print(f"  {breach}")
        return 1
    print(f"standards check passed: {model_count} models, 0 breaches{scope}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
