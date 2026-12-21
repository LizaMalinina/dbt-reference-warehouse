"""The ODCS contract on the small in-memory project of test_column_lineage."""
from __future__ import annotations

from column_lineage import Project
from odcs_contract import build, render, validation_errors
from test_column_lineage import P, manifest, rel  # noqa: F401  (manifest is a pytest fixture)

FCT = f"model.{P}.fct_orders"


def add_test(manifest, name, column, severity="error", **kwargs):
    uid = f"test.{P}.{name}_{column}_{len(manifest['nodes'])}"
    manifest["nodes"][uid] = {
        "resource_type": "test", "package_name": P, "name": uid, "attached_node": FCT, "column_name": column,
        "test_metadata": {"name": name, "kwargs": kwargs}, "config": {"severity": severity}, "depends_on": {"nodes": [FCT]},
    }
    return uid


def contract_of(manifest):
    return build(manifest, Project(manifest), "1.2.3")


def columns_of(contract):
    return {p["name"]: p for p in contract["schema"][0]["properties"]}


def custom(prop, name):
    return next((c["value"] for c in prop["customProperties"] if c["property"] == name), None)


def test_contract_is_valid_odcs_and_describes_the_marts_only(manifest):
    contract = contract_of(manifest)
    assert validation_errors(contract) == []
    assert (contract["apiVersion"], contract["kind"], contract["version"]) == ("v3.2.0", "DataContract", "1.2.3")
    assert [o["name"] for o in contract["schema"]] == ["fct_orders"]  # staging and intermediate models are not promised
    assert list(columns_of(contract)) == ["order_id", "gross", "country", "one"]


def test_lineage_in_the_contract_is_what_the_lineage_script_established(manifest):
    cols = columns_of(contract_of(manifest))
    assert cols["gross"]["transformSourceObjects"] == ["shop.orders"]
    assert custom(cols["gross"], "lineageKind") == "derived"
    assert custom(cols["gross"], "sourceColumns") == ["shop.orders.amt", "shop.orders.tax"]
    assert cols["country"]["transformSourceObjects"] == ["countries"]
    assert custom(cols["one"], "lineageKind") == "constant" and custom(cols["one"], "constantValues") == ["1"]
    assert "transformSourceObjects" not in cols["one"] and cols["one"]["transformDescription"] == "The constant 1."


def test_keys_rules_and_relationships_come_from_tests_with_severity_error(manifest):
    manifest["nodes"][FCT]["meta"] = {"primary_key": "order_id"}
    add_test(manifest, "unique", "order_id")
    add_test(manifest, "not_null", "order_id")
    add_test(manifest, "not_null", "gross", severity="warn")  # a warning is not a promise
    manifest["nodes"][add_test(manifest, "unique", "gross")]["config"]["where"] = "1 = 0"  # nor is a test of no rows
    add_test(manifest, "unique", "country")  # unique but not the declared key
    add_test(manifest, "accepted_values", "country", values=["Estonia", "Unknown"])
    add_test(manifest, "relationships", "country", to="ref('fct_orders')", field="order_id")
    add_test(manifest, "relationships", "gross", to="ref('int_orders')", field="gross")  # not a table of this contract
    contract = contract_of(manifest)
    cols = columns_of(contract)
    assert validation_errors(contract) == []
    assert cols["order_id"]["primaryKey"] is True and cols["order_id"]["required"] is True and cols["order_id"]["unique"] is True
    assert [q["metric"] for q in cols["order_id"]["quality"]] == ["nullValues", "duplicateValues"]
    assert "required" not in cols["gross"] and "quality" not in cols["gross"] and "relationships" not in cols["gross"]
    assert "primaryKey" not in cols["country"] and cols["country"]["unique"] is True
    assert cols["country"]["relationships"] == [{"type": "foreignKey", "to": "fct_orders.order_id"}]
    assert {"type": "library", "metric": "invalidValues", "mustBe": 0, "dimension": "conformity",
            "arguments": {"validValues": ["Estonia", "Unknown"]}} in cols["country"]["quality"]


def test_an_untraced_column_is_stated_as_untraced_and_claims_no_source(manifest):
    manifest["nodes"][FCT]["compiled_code"] = "select order_id from ("
    contract = contract_of(manifest)
    gross = columns_of(contract)["gross"]
    assert validation_errors(contract) == []
    assert "transformSourceObjects" not in gross and custom(gross, "sourceColumns") is None
    assert custom(gross, "lineageKind") == "unresolved"
    assert gross["transformDescription"].startswith("Not traced.") and "verify manually" in gross["transformDescription"]


def test_types_map_to_logical_types_and_unknown_types_get_none(manifest):
    for column, physical in zip(("order_id", "gross", "country", "one"), ("bigint", "decimal(18,2)", "varchar(20)", "geometry")):
        manifest["nodes"][FCT]["columns"][column]["data_type"] = physical
    cols = columns_of(contract_of(manifest))
    assert [cols[c].get("logicalType") for c in cols] == ["integer", "number", "string", None]
    assert cols["one"]["physicalType"] == "geometry"


def test_the_validator_rejects_a_contract_that_breaks_the_standard(manifest):
    contract = contract_of(manifest)
    contract["kind"] = "Table"
    contract["schema"][0]["properties"][0]["logicalType"] = "money"
    errors = validation_errors(contract)
    assert any(e.startswith("kind:") for e in errors) and any("logicalType" in e for e in errors)


def test_the_same_manifest_always_gives_the_same_file(manifest):
    import copy

    assert render(contract_of(copy.deepcopy(manifest))) == render(contract_of(copy.deepcopy(manifest)))


def test_a_primary_key_is_stated_only_when_it_is_declared_and_tested(manifest):
    add_test(manifest, "unique", "order_id")
    add_test(manifest, "not_null", "order_id")
    assert "primaryKey" not in columns_of(contract_of(manifest))["order_id"]  # tested, but the model does not name its key
    manifest["nodes"][FCT]["meta"] = {"primary_key": "country"}
    cols = columns_of(contract_of(manifest))
    assert "primaryKey" not in cols["order_id"] and "primaryKey" not in cols["country"]  # named, but not tested
    add_test(manifest, "unique", "country")
    add_test(manifest, "not_null", "country")
    cols = columns_of(contract_of(manifest))
    assert cols["country"]["primaryKey"] is True and "primaryKey" not in cols["order_id"]  # not the first column
