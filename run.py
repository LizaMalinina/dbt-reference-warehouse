"""Build and check the reference warehouse.

    python run.py build    install dbt packages, load data/raw into DuckDB,
                           replay the company deliveries through the snapshot,
                           then run every model, seed and test
    python run.py check    lint the SQL, run dbt-project-evaluator and the
                           custom standards checks (does not need a build)
    python run.py lineage  compile the models and write column lineage, the
                           data dictionary (docs/data-dictionary.md) and the
                           ODCS data contract (contracts/)
    python run.py docs     generate the dbt documentation site
    python run.py deps     install the dbt packages if they are not installed
                           yet (used by the pre-commit hooks)

Each command exits non-zero on the first failure, so it can be used in CI.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
DATABASE = ROOT / "warehouse.duckdb"

# Raw tables that are loaded once. company_states is loaded once per delivery.
STATIC_TABLES = [
    "annual_reports",
    "report_revenue_by_activity",
    "report_revenue_by_country",
    "emtak_activities",
]
EVALUATOR = "package:dbt_project_evaluator"
EXCEPTIONS_SEED = "dbt_project_evaluator_exceptions"


def dbt(*args: str) -> None:
    """Run one dbt command in this process and stop on failure."""
    from dbt.cli.main import dbtRunner

    print(f"\n$ dbt {' '.join(args)}", flush=True)
    result = dbtRunner().invoke([*args, "--project-dir", str(ROOT), "--profiles-dir", str(ROOT)])
    if not result.success:
        sys.exit(f"FAILED: dbt {' '.join(args)}")


def ensure_packages() -> None:
    """Install the dbt packages on a fresh clone. dbt cannot parse the project without them."""
    packages = ROOT / "dbt_packages"
    if not packages.is_dir() or not any(packages.iterdir()):
        dbt("deps")


def load(table_name: str, path: Path) -> None:
    relative = path.relative_to(ROOT).as_posix()
    dbt(
        "run-operation",
        "load_raw_table",
        "--args",
        f"{{table_name: {table_name}, file_path: {relative}}}",
    )


def build() -> None:
    # Start from an empty database so that the snapshot replay is repeatable.
    for leftover in (DATABASE, DATABASE.with_suffix(".duckdb.wal")):
        leftover.unlink(missing_ok=True)

    dbt("deps")

    # Replay the deliveries in date order. Each one replaces the source table,
    # exactly as a daily full load would, and the snapshot records what changed.
    deliveries = sorted((RAW / "company_states").glob("company_states_*.csv"))
    if not deliveries:
        sys.exit(f"no company_states deliveries found in {RAW / 'company_states'}")
    for delivery in deliveries:
        load("company_states", delivery)
        dbt("snapshot")

    for table_name in STATIC_TABLES:
        load(table_name, RAW / f"{table_name}.csv")

    # Everything except the snapshot (already current) and the project
    # evaluator (run by `check`).
    dbt(
        "build",
        "--exclude",
        "resource_type:snapshot",
        EVALUATOR,
        EXCEPTIONS_SEED,
    )

    # The first build creates the incremental fact from nothing. Run it once
    # more so that its incremental branch and its tests are exercised too.
    dbt("build", "--select", "fct_annual_reports")


def run_step(title: str, command: list[str]) -> bool:
    print(f"\n== {title}", flush=True)
    return subprocess.run(command, cwd=ROOT, check=False).returncode == 0


def check() -> None:
    python = sys.executable
    dbt_cli = [python, "-c", "from dbt.cli.main import cli; cli()"]
    location = ["--project-dir", str(ROOT), "--profiles-dir", str(ROOT)]
    ensure_packages()
    results = {
        "sqlfluff lint": run_step(
            "SQL lint (sqlfluff)",
            [python, "-m", "sqlfluff", "lint", "models", "tests"],
        ),
        "dbt-project-evaluator": run_step(
            "Project structure (dbt-project-evaluator)",
            [*dbt_cli, "build", "--select", EVALUATOR, EXCEPTIONS_SEED, *location],
        ),
        "custom standards": run_step(
            "Naming, layering and documentation rules (scripts/check_standards.py)",
            [python, "scripts/check_standards.py"],
        ),
        "checker self-tests": run_step(
            "Tests of the standards checker, the lineage script and the contract generator (pytest)",
            [python, "-m", "pytest", "-q", "scripts"],
        ),
        # Every mart column must trace to source columns, and the committed data
        # dictionary and ODCS contract must match what the project says today.
        "column lineage": run_step(
            "Compile the models (dbt compile)",
            [*dbt_cli, "compile", "--quiet", "--exclude", EVALUATOR, EXCEPTIONS_SEED, *location],
        )
        and run_step(
            "Column lineage and data dictionary (scripts/column_lineage.py --check)",
            [python, "scripts/column_lineage.py", "--check"],
        )
        and run_step(
            "ODCS data contract (scripts/odcs_contract.py --check)",
            [python, "scripts/odcs_contract.py", "--check"],
        ),
    }
    print("\n== Summary")
    for name, passed in results.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    if not all(results.values()):
        sys.exit(1)


def lineage() -> None:
    dbt("compile", "--quiet", "--exclude", EVALUATOR, EXCEPTIONS_SEED)
    for script in ("scripts/column_lineage.py", "scripts/odcs_contract.py"):
        if subprocess.run([sys.executable, script], cwd=ROOT, check=False).returncode != 0:
            sys.exit(f"FAILED: {script}")


def docs() -> None:
    # The evaluator's own models are not part of the documented warehouse, and
    # they only exist after `check` has run against the current database.
    dbt("docs", "generate", "--exclude", EVALUATOR, EXCEPTIONS_SEED)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("command", choices=["build", "check", "lineage", "docs", "deps"])
    command = parser.parse_args().command
    os.chdir(ROOT)  # relative paths in the profile and the loader resolve from the repository
    {"build": build, "check": check, "lineage": lineage, "docs": docs, "deps": ensure_packages}[command]()


if __name__ == "__main__":
    main()
