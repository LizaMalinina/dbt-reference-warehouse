"""Every rule of check_standards.py must fire on a manifest that breaks it, and only that rule.

The tests build a small manifest in memory (one staging, one intermediate, one
dimension and two fact models, with their tests, all compliant) and then break
it one rule at a time.
"""
from __future__ import annotations

import copy

import pytest

from check_standards import check

PROJECT = "demo"


def model(name, path, parents, description="A model.", columns=None, contract=False, materialized="view", primary_key=None):
    return {
        "resource_type": "model", "package_name": PROJECT, "name": name, "unique_id": f"model.{PROJECT}.{name}",
        "original_file_path": path, "depends_on": {"nodes": parents}, "description": description,
        "columns": {c: {"description": f"Column {c}.", "data_type": "integer"} for c in (columns or [])},
        "contract": {"enforced": contract}, "config": {"materialized": materialized},
        "meta": {"primary_key": primary_key} if primary_key else {},
    }


def generic_test(model_name, column, kind, **kwargs):
    """A generic test on a column, or on the model when column is None."""
    name = f"{kind}_{model_name}_{column or '_'.join(kwargs.get('combination_of_columns', []))}"
    uid = f"test.{PROJECT}.{name}"
    return uid, {"resource_type": "test", "package_name": PROJECT, "unique_id": uid, "name": name, "column_name": column,
                 "attached_node": f"model.{PROJECT}.{model_name}", "test_metadata": {"name": kind, "kwargs": kwargs},
                 "config": {"severity": "ERROR"}}


def singular_test(name, severity):
    uid = f"test.{PROJECT}.{name}"
    return uid, {"resource_type": "test", "package_name": PROJECT, "unique_id": uid, "name": name, "config": {"severity": severity}}


def add_test(manifest, *args, **kwargs):
    uid, test = generic_test(*args, **kwargs)
    manifest["nodes"][uid] = test
    return test


@pytest.fixture
def manifest():
    nodes = {}
    for m in [
        model("stg_shop__orders", "models/staging/shop/stg_shop__orders.sql", ["source.demo.shop.orders"]),
        model("int_orders", "models/intermediate/int_orders.sql", [f"model.{PROJECT}.stg_shop__orders"]),
        model("dim_customer", "models/marts/dim_customer.sql", [f"model.{PROJECT}.stg_shop__orders"],
              columns=["customer_key", "name", "status_code"], contract=True, materialized="table", primary_key="customer_key"),
        model("fct_orders", "models/marts/fct_orders.sql", [f"model.{PROJECT}.int_orders"], description="Orders. Grain: one row per order.",
              columns=["order_id", "customer_key", "amount"], contract=True, materialized="incremental", primary_key="order_id"),
        # order_id is a foreign key here although its name does not end in _key
        model("fct_order_lines", "models/marts/fct_order_lines.sql", [f"model.{PROJECT}.int_orders"],
              description="Order lines. Grain: one row per order line.",
              columns=["order_line_key", "order_id", "amount"], contract=True, materialized="table", primary_key="order_line_key"),
    ]:
        nodes[m["unique_id"]] = m
    for args in [("dim_customer", "customer_key", "unique"), ("dim_customer", "customer_key", "not_null"),
                 ("dim_customer", "status_code", "accepted_values"),
                 ("fct_orders", "order_id", "unique"), ("fct_orders", "order_id", "not_null"),
                 ("fct_orders", "customer_key", "not_null"), ("fct_orders", "customer_key", "relationships"),
                 ("fct_order_lines", "order_line_key", "unique"), ("fct_order_lines", "order_line_key", "not_null"),
                 ("fct_order_lines", "order_id", "not_null"), ("fct_order_lines", "order_id", "relationships")]:
        uid, node = generic_test(*args)
        nodes[uid] = node
    for args in [("assert_amounts_reconcile", "ERROR"), ("warn_orders_without_lines", "warn")]:
        uid, node = singular_test(*args)
        nodes[uid] = node
    return {"metadata": {"project_name": PROJECT}, "nodes": nodes}


def rules(manifest):
    return sorted({breach.split()[0] for breach in check(manifest)[1]})


def node(manifest, name):
    return manifest["nodes"][f"model.{PROJECT}.{name}"]


def data_test(manifest, name):
    return manifest["nodes"][f"test.{PROJECT}.{name}"]


def test_a_compliant_project_has_no_breaches(manifest):
    assert check(manifest) == (5, [])


def test_other_packages_are_ignored(manifest):
    foreign = model("whatever", "models/x.sql", ["source.other.a.b"], description="")
    foreign["package_name"] = "some_package"
    manifest["nodes"]["model.some_package.whatever"] = foreign
    uid, warning = singular_test("not_named_as_a_warning", "warn")
    warning["package_name"] = "some_package"
    manifest["nodes"][uid] = warning
    assert check(manifest) == (5, [])


def test_the_primary_key_is_the_declared_column_wherever_it_stands(manifest):
    columns = node(manifest, "fct_orders")["columns"]
    node(manifest, "fct_orders")["columns"] = {name: columns[name] for name in ("amount", "customer_key", "order_id")}
    assert check(manifest) == (5, [])


def test_meta_under_config_declares_the_primary_key_too(manifest):
    dim = node(manifest, "dim_customer")
    dim["config"]["meta"] = dim.pop("meta")
    assert check(manifest) == (5, [])


@pytest.mark.parametrize("kind,kwargs", [("relationships", {}), ("unique", {}),
                                         ("unique_combination_of_columns", {"combination_of_columns": ["name", "status_code"]})])
def test_a_code_column_may_be_bound_by_other_tests_than_accepted_values(manifest, kind, kwargs):
    del manifest["nodes"][f"test.{PROJECT}.accepted_values_dim_customer_status_code"]
    add_test(manifest, "dim_customer", None if kwargs else "status_code", kind, **kwargs)
    add_test(manifest, "dim_customer", "status_code", "not_null")  # a relationships test makes it a foreign key
    assert check(manifest) == (5, [])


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
    # correctly named as a warning (N05), but a key test that only warns protects nothing
    data_test(m, "unique_dim_customer_customer_key").update(name="warn_customer_key_repeats", config={"severity": "warn"})


def break_k01_threshold_raised(m):
    """A key test that only fails above a million duplicates protects nothing."""
    data_test(m, "unique_dim_customer_customer_key")["config"]["error_if"] = "> 1000000"


def break_k01_rows_filtered(m):
    data_test(m, "unique_dim_customer_customer_key")["config"]["where"] = "1 = 0"


def break_k01_rows_limited(m):
    data_test(m, "not_null_dim_customer_customer_key")["config"]["limit"] = 0


def break_k02_rows_limited(m):
    data_test(m, "relationships_fct_orders_customer_key")["config"]["limit"] = 10


def break_k02_not_null_filtered(m):
    data_test(m, "not_null_fct_orders_customer_key")["config"]["where"] = "amount > 0"


def break_v01_threshold_raised(m):
    data_test(m, "accepted_values_dim_customer_status_code")["config"]["error_if"] = ">100"


def break_k01_not_declared(m):
    node(m, "dim_customer")["meta"] = {}


def break_k01_declares_an_unknown_column(m):
    node(m, "dim_customer")["meta"]["primary_key"] = "customer_id"


def break_k02_warn_severity(m):
    data_test(m, "relationships_fct_orders_customer_key").update(name="warn_customer_is_missing", config={"severity": "WARN"})


def break_k02_named_like_a_primary_key(m):
    del m["nodes"][f"test.{PROJECT}.relationships_fct_order_lines_order_id"]


def break_k02_relationships_test_without_not_null(m):
    add_test(m, "dim_customer", "name", "relationships")


def break_v01(m):
    del m["nodes"][f"test.{PROJECT}.accepted_values_dim_customer_status_code"]


def break_v01_warn_severity(m):
    data_test(m, "accepted_values_dim_customer_status_code").update(name="warn_status_is_not_listed", config={"severity": "warn"})


def break_n05_generic_test_warns(m):
    add_test(m, "fct_orders", "amount", "not_null")["config"]["severity"] = "warn"


def break_n05_singular_test_warns(m):
    data_test(m, "assert_amounts_reconcile")["config"]["severity"] = "Warn"


def break_n05_warning_name_on_a_failing_test(m):
    data_test(m, "warn_orders_without_lines")["config"]["severity"] = "error"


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
    ("N05", break_n05_generic_test_warns), ("N05", break_n05_singular_test_warns), ("N05", break_n05_warning_name_on_a_failing_test),
    ("L01", break_l01), ("L01", break_l01_snapshot), ("L02", break_l02), ("L02", break_l02_seed), ("L02", break_l02_model),
    ("L03", break_l03), ("L04", break_l04_intermediate_reads_mart), ("L04", break_l04_fact_reads_dimension),
    ("M01", break_m01_mart_as_view), ("M01", break_m01_staging_as_table),
    ("D01", break_d01), ("D02", break_d02_description), ("D02", break_d02_data_type), ("D03", break_d03), ("D03", break_d03_placeholder),
    ("C01", break_c01),
    ("K01", break_k01), ("K01", break_k01_warn_severity), ("K01", break_k01_not_declared), ("K01", break_k01_declares_an_unknown_column),
    ("K01", break_k01_threshold_raised), ("K01", break_k01_rows_filtered), ("K01", break_k01_rows_limited),
    ("K02", break_k02_rows_limited), ("K02", break_k02_not_null_filtered), ("V01", break_v01_threshold_raised),
    ("K02", break_k02), ("K02", break_k02_warn_severity), ("K02", break_k02_named_like_a_primary_key),
    ("K02", break_k02_relationships_test_without_not_null),
    ("V01", break_v01), ("V01", break_v01_warn_severity),
]


def test_a_value_test_may_leave_rows_out_but_a_key_test_may_not(manifest):
    """The unknown member of a dimension is not in the list a code is checked against."""
    filtered = copy.deepcopy(manifest)
    data_test(filtered, "relationships_fct_orders_customer_key")["config"]["where"] = "customer_key <> 'unknown'"
    data_test(filtered, "accepted_values_dim_customer_status_code")["config"]["where"] = "customer_key <> 'unknown'"
    assert rules(filtered) == []


def test_the_default_threshold_written_out_still_protects(manifest):
    """dbt records the default as "!= 0"; "> 0" says the same."""
    for threshold in ("!= 0", "!=0", "> 0"):
        explicit = copy.deepcopy(manifest)
        data_test(explicit, "unique_dim_customer_customer_key")["config"]["error_if"] = threshold
        assert rules(explicit) == []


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
        if len(cells) > 2 and len(cells[1]) == 3 and cells[1][0] in "NLDCKMV" and cells[1][1:].isdigit():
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
