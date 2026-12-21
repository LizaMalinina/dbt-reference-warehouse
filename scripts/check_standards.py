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
# Columns that hold a code or a status draw their values from a list (V01).
LISTED_VALUE_SUFFIXES = ("_code", "_status")
# Tests that bind a column to a list of values. A column that is unique, alone
# or in combination, is itself the list.
VALUE_TESTS = {"accepted_values", "relationships", "unique", "unique_combination_of_columns"}
WARN_PREFIX = "warn_"


def layer_of(node: dict) -> str | None:
    """Return the layer folder a model lives in (first folder under models/)."""
    parts = Path(node["original_file_path"]).parts
    return parts[1] if len(parts) > 2 and parts[0] == "models" else None


def severity_of(node: dict) -> str:
    return str((node.get("config") or {}).get("severity", "error")).lower()


FILTERABLE_TESTS = {"accepted_values", "relationships"}  # may leave rows out with `where`, for example the unknown member


def fails_the_build(node: dict, every_row: bool = True) -> bool:
    """Does one failing row of this test fail the build?

    Only then does the test protect anything. Severity warn does not, and
    neither does a test whose threshold was raised (error_if) or that stops
    counting early (limit). With every_row, a test that looks at some of the
    rows only (where) does not count either.
    """
    config = node.get("config") or {}
    threshold = str(config.get("error_if") or "!= 0").replace(" ", "")
    if severity_of(node) != "error" or threshold not in ("!=0", ">0") or config.get("limit") is not None:
        return False
    return not (every_row and config.get("where"))


def project_tests(manifest: dict, project: str) -> list[dict]:
    """The data tests of the project itself, in a fixed order."""
    return sorted(
        (
            node
            for node in manifest["nodes"].values()
            if node["resource_type"] == "test" and node["package_name"] == project
        ),
        key=lambda node: node["unique_id"],
    )


def tests_by_column(manifest: dict, project: str, errors_only: bool = True) -> dict[tuple[str, str], set[str]]:
    """Map (model unique_id, column) to the names of generic tests on it.

    By default only tests that fail the build count (see fails_the_build): a
    test with severity warn or a raised threshold protects nothing. A key test
    (unique, not_null) must look at every row; a value test may leave rows out
    with `where`, because the unknown member of a dimension is not in the
    list it is checked against. A model-level unique_combination_of_columns
    test counts for each column it names.
    """
    found: dict[tuple[str, str], set[str]] = {}
    for node in project_tests(manifest, project):
        metadata = node.get("test_metadata") or {}
        attached = node.get("attached_node")
        if not metadata or not attached:
            continue
        if errors_only and not fails_the_build(node, every_row=metadata["name"] not in FILTERABLE_TESTS):
            continue
        columns = [node["column_name"]] if node.get("column_name") else []
        if metadata["name"] == "unique_combination_of_columns":
            columns = list((metadata.get("kwargs") or {}).get("combination_of_columns") or [])
        for column in columns:
            found.setdefault((attached, column), set()).add(metadata["name"])
    return found


def declared_primary_key(node: dict) -> str | None:
    """The column a model names as its primary key in meta.primary_key, if it names one."""
    meta = {**((node.get("config") or {}).get("meta") or {}), **(node.get("meta") or {})}
    key = meta.get("primary_key")
    return key if isinstance(key, str) and key.strip() else None


def mart_primary_keys(manifest: dict, project: str) -> dict[str, list[str]]:
    """Map each declared primary key column to the marts that declare it."""
    found: dict[str, list[str]] = {}
    for node in manifest["nodes"].values():
        if node["resource_type"] == "model" and node["package_name"] == project and layer_of(node) == "marts":
            key = declared_primary_key(node)
            if key:
                found.setdefault(key, []).append(node["name"])
    return found


def check_tests(manifest: dict, project: str) -> list[str]:
    """Return the breaches of the project's data tests."""
    breaches: list[str] = []
    for node in project_tests(manifest, project):
        # N05: a test warns if and only if its name says so.
        warns = severity_of(node) == "warn"
        named = node["name"].startswith(WARN_PREFIX)
        if warns and not named:
            breaches.append(
                f"N05 {node['name']}: a test with severity warn must be named {WARN_PREFIX}*; "
                "every other test fails the build"
            )
        if named and not warns:
            breaches.append(f"N05 {node['name']}: a test named {WARN_PREFIX}* must have severity warn")
    return breaches


def check_model(
    node: dict,
    manifest: dict,
    column_tests: dict,
    any_severity_tests: dict | None = None,
    primary_keys: dict | None = None,
) -> list[str]:
    """Return the breaches of one model.

    column_tests holds the tests with severity error, any_severity_tests all
    of them, primary_keys the declared primary keys of all marts.
    """
    any_severity_tests = column_tests if any_severity_tests is None else any_severity_tests
    primary_keys = primary_keys or {}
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

    # K01: the mart names its primary key, and that column is tested unique and not_null.
    columns = list(node["columns"])
    primary_key = declared_primary_key(node)
    if primary_key is None:
        breaches.append(f"K01 {name}: marts must name their primary key column in meta.primary_key")
    elif primary_key not in columns:
        breaches.append(f"K01 {name}: meta.primary_key names {primary_key}, which is not a declared column")
    else:
        missing = {"unique", "not_null"} - column_tests.get((uid, primary_key), set())
        if missing:
            breaches.append(f"K01 {name}.{primary_key}: primary key needs tests {sorted(missing)}")

    for column_name in columns:
        if column_name == primary_key:
            continue
        error_tests = column_tests.get((uid, column_name), set())

        # K02: a column is a foreign key when its name ends in _key, when it is
        # named like the primary key of another mart, or when it carries a
        # relationships test of any severity. A foreign key has not_null and
        # relationships tests. Not applied while K01 leaves the mart's own key
        # unknown: that key would be reported as a foreign key.
        referenced = [mart for mart in primary_keys.get(column_name, []) if mart != name]
        if primary_key in columns and (
            column_name.endswith("_key")
            or referenced
            or "relationships" in any_severity_tests.get((uid, column_name), set())
        ):
            missing = {"not_null", "relationships"} - error_tests
            if missing:
                why = f" (primary key of {', '.join(sorted(referenced))})" if referenced else ""
                breaches.append(f"K02 {name}.{column_name}: foreign key{why} needs tests {sorted(missing)}")

        # V01: a code or status column is bound to a list of values by a test.
        if column_name.endswith(LISTED_VALUE_SUFFIXES) and not error_tests & VALUE_TESTS:
            breaches.append(
                f"V01 {name}.{column_name}: code and status columns need an accepted_values or "
                "relationships test, or a unique test if the column is itself the list"
            )

    return breaches


def check(manifest: dict) -> tuple[int, list[str]]:
    """Return (number of models checked, breaches)."""
    project = manifest["metadata"]["project_name"]
    column_tests = tests_by_column(manifest, project)
    any_severity_tests = tests_by_column(manifest, project, errors_only=False)
    primary_keys = mart_primary_keys(manifest, project)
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
        breaches.extend(check_model(node, manifest, column_tests, any_severity_tests, primary_keys))
    breaches.extend(check_tests(manifest, project))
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
