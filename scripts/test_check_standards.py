"""Every rule of check_standards.py must fire on a manifest that breaks it, and only that rule.

The tests build a small manifest in memory (one staging, one intermediate, one
dimension and one fact model, all compliant) and then break it one rule at a time.
"""
from __future__ import annotations

import copy

import pytest

from check_standards import check

PROJECT = "demo"


def model(name, path, parents, description="A model.", columns=None, contract=False, materialized="view"):
    return {
        "resource_type": "model", "package_name": PROJECT, "name": name, "unique_id": f"model.{PROJECT}.{name}",
        "original_file_path": path, "depends_on": {"nodes": parents}, "description": description,
        "columns": {c: {"description": f"Column {c}.", "data_type": "integer"} for c in (columns or [])},
        "contract": {"enforced": contract}, "config": {"materialized": materialized},
    }


def generic_test(model_name, column, kind):
    uid = f"test.{PROJECT}.{kind}_{model_name}_{column}"
    return uid, {"resource_type": "test", "package_name": PROJECT, "unique_id": uid, "column_name": column,
                 "attached_node": f"model.{PROJECT}.{model_name}", "test_metadata": {"name": kind}, "config": {"severity": "ERROR"}}


@pytest.fixture
def manifest():
    nodes = {}
    for m in [
        model("stg_shop__orders", "models/staging/shop/stg_shop__orders.sql", ["source.demo.shop.orders"]),
        model("int_orders", "models/intermediate/int_orders.sql", [f"model.{PROJECT}.stg_shop__orders"]),
        model("dim_customer", "models/marts/dim_customer.sql", [f"model.{PROJECT}.stg_shop__orders"], columns=["customer_key", "name"], contract=True,
              materialized="table"),
        model("fct_orders", "models/marts/fct_orders.sql", [f"model.{PROJECT}.int_orders"], description="Orders. Grain: one row per order.",
              columns=["order_key", "customer_key", "amount"], contract=True, materialized="incremental"),
    ]:
        nodes[m["unique_id"]] = m
    for args in [("dim_customer", "customer_key", "unique"), ("dim_customer", "customer_key", "not_null"),
                 ("fct_orders", "order_key", "unique"), ("fct_orders", "order_key", "not_null"),
                 ("fct_orders", "customer_key", "not_null"), ("fct_orders", "customer_key", "relationships")]:
        uid, node = generic_test(*args)
        nodes[uid] = node
    return {"metadata": {"project_name": PROJECT}, "nodes": nodes}


def rules(manifest):
    return sorted({breach.split()[0] for breach in check(manifest)[1]})


def node(manifest, name):
    return manifest["nodes"][f"model.{PROJECT}.{name}"]


def test_a_compliant_project_has_no_breaches(manifest):
    assert check(manifest) == (4, [])


def test_other_packages_are_ignored(manifest):
    foreign = model("whatever", "models/x.sql", ["source.other.a.b"], description="")
    foreign["package_name"] = "some_package"
    manifest["nodes"]["model.some_package.whatever"] = foreign
    assert check(manifest) == (4, [])


def break_n01(m):
    node(m, "int_orders")["original_file_path"] = "models/reporting/int_orders.sql"


def break_n02(m):
    node(m, "int_orders")["name"] = "orders_enriched"


def break_n03(m):
    node(m, "stg_shop__orders")["name"] = "stg_orders"


def break_n04(m):
    cols = node(m, "dim_customer")["columns"]
    cols["CustomerName"] = cols.pop("name")


def break_l01(m):
    node(m, "int_orders")["depends_on"]["nodes"] = ["source.demo.shop.orders"]


def break_l02(m):
    node(m, "stg_shop__orders")["depends_on"]["nodes"] = ["source.demo.shop.orders", "source.demo.shop.customers"]


def break_l01_snapshot(m):
    node(m, "int_orders")["depends_on"]["nodes"] = [f"model.{PROJECT}.stg_shop__orders", "snapshot.demo.snap_orders"]


def break_l02_seed(m):
    node(m, "stg_shop__orders")["depends_on"]["nodes"] = ["source.demo.shop.orders", "seed.demo.country_names"]


def break_l02_model(m):
    node(m, "stg_shop__orders")["depends_on"]["nodes"] = ["source.demo.shop.orders", f"model.{PROJECT}.int_orders"]


def break_l04_intermediate_reads_mart(m):
    node(m, "int_orders")["depends_on"]["nodes"].append(f"model.{PROJECT}.dim_customer")


def break_l04_fact_reads_dimension(m):
    node(m, "fct_orders")["depends_on"]["nodes"].append(f"model.{PROJECT}.dim_customer")


def break_m01_mart_as_view(m):
    node(m, "dim_customer")["config"]["materialized"] = "view"


def break_m01_staging_as_table(m):
    node(m, "stg_shop__orders")["config"]["materialized"] = "table"


def break_d03_placeholder(m):
    node(m, "fct_orders")["description"] = "Orders. Grain: TBD"


def break_k01_warn_severity(m):
    m["nodes"][f"test.{PROJECT}.unique_dim_customer_customer_key"]["config"]["severity"] = "warn"


def break_k02_warn_severity(m):
    m["nodes"][f"test.{PROJECT}.relationships_fct_orders_customer_key"]["config"]["severity"] = "WARN"


def break_l03(m):
    node(m, "fct_orders")["depends_on"]["nodes"] = [f"model.{PROJECT}.stg_shop__orders"]


def break_d01(m):
    node(m, "int_orders")["description"] = "  "


def break_d02_description(m):
    node(m, "dim_customer")["columns"]["name"]["description"] = ""


def break_d02_data_type(m):
    node(m, "dim_customer")["columns"]["name"]["data_type"] = None


def break_d03(m):
    node(m, "fct_orders")["description"] = "Orders."


def break_c01(m):
    node(m, "dim_customer")["contract"]["enforced"] = False


def break_k01(m):
    del m["nodes"][f"test.{PROJECT}.unique_dim_customer_customer_key"]


def break_k02(m):
    del m["nodes"][f"test.{PROJECT}.relationships_fct_orders_customer_key"]


CASES = [
    ("N01", break_n01), ("N02", break_n02), ("N03", break_n03), ("N04", break_n04),
    ("L01", break_l01), ("L01", break_l01_snapshot), ("L02", break_l02), ("L02", break_l02_seed), ("L02", break_l02_model),
    ("L03", break_l03), ("L04", break_l04_intermediate_reads_mart), ("L04", break_l04_fact_reads_dimension),
    ("M01", break_m01_mart_as_view), ("M01", break_m01_staging_as_table),
    ("D01", break_d01), ("D02", break_d02_description), ("D02", break_d02_data_type), ("D03", break_d03), ("D03", break_d03_placeholder),
    ("C01", break_c01), ("K01", break_k01), ("K01", break_k01_warn_severity), ("K02", break_k02), ("K02", break_k02_warn_severity),
]


@pytest.mark.parametrize("rule,mutate", CASES, ids=[f"{rule}-{fn.__name__}" for rule, fn in CASES])
def test_each_rule_fires_alone(manifest, rule, mutate):
    broken = copy.deepcopy(manifest)
    mutate(broken)
    assert rules(broken) == [rule]


def test_every_documented_rule_has_a_case():
    from pathlib import Path

    documented = set()
    for line in (Path(__file__).resolve().parent.parent / "docs" / "standards.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.split("|")]
        # T rules belong to scripts/column_lineage.py and are tested in test_column_lineage.py
        if len(cells) > 2 and len(cells[1]) == 3 and cells[1][0] in "NLDCKM" and cells[1][1:].isdigit():
            documented.add(cells[1])
    assert documented == {rule for rule, _fn in CASES}


def test_the_project_itself_passes_when_a_manifest_exists():
    """Against the real manifest of this repository, if a dbt command has produced one."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "target" / "manifest.json"
    if not path.exists():
        pytest.skip("no target/manifest.json: run `dbt parse` first")
    count, breaches = check(json.loads(path.read_text(encoding="utf-8")))
    assert count >= 18 and breaches == []
