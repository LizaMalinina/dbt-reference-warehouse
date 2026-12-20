"""Column lineage on a small project built in memory: one source, a seed, a snapshot and four models."""
from __future__ import annotations

import pytest

from column_lineage import Project

P = "demo"


def rel(schema, name):
    return f'"db"."{schema}"."{name}"'


def node(kind, name, schema, sql=None, parents=(), columns=(), path=None, config=None):
    uid = f"{kind}.{P}.{name}"
    return uid, {
        "resource_type": kind, "package_name": P, "name": name, "alias": name, "database": "db", "schema": schema,
        "original_file_path": path or f"models/{schema}/{name}.sql", "compiled_code": sql,
        "depends_on": {"nodes": list(parents)}, "columns": {c: {"description": f"The {c}.", "data_type": "text"} for c in columns},
        "description": f"Model {name}.", "config": config or {},
    }


@pytest.fixture
def manifest():
    src = "source.demo.shop.orders"
    sources = {src: {"resource_type": "source", "package_name": P, "name": "orders", "identifier": "orders", "database": "db", "schema": "raw",
                     "columns": {c: {} for c in ("id", "cust", "amt", "tax", "loaded")}}}
    nodes = dict([
        node("seed", "countries", "ref", columns=("code", "label"), path="seeds/missing.csv"),
        node("snapshot", "snap_orders", "snapshots", f"select * from {rel('raw', 'orders')}", [src], config={"unique_key": "id", "updated_at": "loaded"}),
        node("model", "stg_shop__orders", "staging",
             f"with s as (select * from {rel('raw', 'orders')}) select id as order_id, cust as customer_code, cast(amt as decimal) as amount, tax from s", [src]),
        node("model", "int_orders", "intermediate",
             f"with o as (select * from {rel('staging', 'stg_shop__orders')}), c as (select * from {rel('ref', 'countries')}) "
             "select o.order_id, o.amount + o.tax as gross, c.label as country, 1 as one from o left join c on o.customer_code = c.code",
             [f"model.{P}.stg_shop__orders", f"seed.{P}.countries"]),
        node("model", "fct_orders", "marts",
             f"select order_id, gross, country, one from {rel('intermediate', 'int_orders')} union all select -1, 0, 'Unknown', 1",
             [f"model.{P}.int_orders"], columns=("order_id", "gross", "country", "one"), path="models/marts/fct_orders.sql"),
    ])
    return {"metadata": {"project_name": P, "adapter_type": "duckdb"}, "nodes": nodes, "sources": sources}


def names(pairs):
    return sorted(f"{uid.split('.', 2)[2]}.{col}" for uid, col in pairs)


def test_columns_are_traced_to_source_and_seed_columns(manifest):
    p = Project(manifest)
    fct = f"model.{P}.fct_orders"
    assert p.columns[fct] == ["order_id", "gross", "country", "one"]
    assert names(p.sources_of(fct, "order_id")) == ["shop.orders.id"]
    assert names(p.sources_of(fct, "gross")) == ["shop.orders.amt", "shop.orders.tax"]
    assert names(p.sources_of(fct, "country")) == ["countries.label"]  # the join key is not lineage
    assert p.sources_of(fct, "one") == set()
    assert [p.overall_kind(fct, c) for c in p.columns[fct]] == ["renamed", "derived", "renamed", "constant"]
    assert p.constants_of(fct, "one") == {"1"} and p.constants_of(fct, "country") == {"'Unknown'"}
    assert p.unresolved_in_marts() == []


def test_star_is_expanded_from_upstream_columns(manifest):
    p = Project(manifest)
    stg = f"model.{P}.stg_shop__orders"
    assert p.columns[stg] == ["order_id", "customer_code", "amount", "tax"]
    assert p.direct[stg]["tax"]["kind"] == "copied" and p.direct[stg]["order_id"]["kind"] == "renamed"
    assert p.direct[stg]["amount"]["kind"] == "derived"  # a cast is a computation


def test_snapshot_adds_its_own_columns(manifest):
    p = Project(manifest)
    snap = f"snapshot.{P}.snap_orders"
    assert p.columns[snap][-4:] == ["dbt_scd_id", "dbt_updated_at", "dbt_valid_from", "dbt_valid_to"]
    assert names(p.sources_of(snap, "dbt_valid_from")) == ["shop.orders.loaded"]
    assert names(p.sources_of(snap, "dbt_scd_id")) == ["shop.orders.id", "shop.orders.loaded"]


def test_impact_lists_everything_downstream(manifest):
    p = Project(manifest)
    hits = names(p.impact_of("source.demo.shop.orders", "amt"))
    assert hits == ["fct_orders.gross", "int_orders.gross", "snap_orders.amt", "stg_shop__orders.amount"]
    assert names(p.impact_of("source.demo.shop.orders", "loaded")) == [
        "snap_orders.dbt_scd_id", "snap_orders.dbt_updated_at", "snap_orders.dbt_valid_from", "snap_orders.dbt_valid_to", "snap_orders.loaded"]


def test_what_cannot_be_traced_is_reported_not_guessed(manifest):
    manifest["nodes"][f"model.{P}.int_orders"]["compiled_code"] = "select o.order_id from ("
    p = Project(manifest)
    assert p.unresolved_in_marts() == ["fct_orders.order_id", "fct_orders.gross", "fct_orders.country", "fct_orders.one"]
    assert "unresolved" in p.dictionary()


def test_an_unanalysable_model_lists_where_to_look_without_claiming_sources(manifest):
    manifest["nodes"][f"model.{P}.fct_orders"]["compiled_code"] = "select order_id from ("
    p = Project(manifest)
    fct = f"model.{P}.fct_orders"
    entry = p.direct[fct]["gross"]
    assert entry["kind"] == "unresolved" and entry["from"] == [] and entry["possible_relations"] == ["int_orders"]
    assert "verify manually" in entry["note"] and p.sources_of(fct, "gross") == set()  # a candidate is not a source
    assert "not traced; selects from `int_orders` (verify manually)" in p.dictionary()
    assert p.as_json()["fct_orders"]["columns"]["gross"]["sources"] == []


def test_the_same_manifest_always_gives_the_same_output(manifest):
    import copy
    import json

    first, second = Project(copy.deepcopy(manifest)), Project(copy.deepcopy(manifest))
    assert first.dictionary() == second.dictionary()
    assert json.dumps(first.as_json(), sort_keys=True) == json.dumps(second.as_json(), sort_keys=True)


def test_a_relation_outside_the_project_is_unresolved(manifest):
    manifest["nodes"][f"model.{P}.fct_orders"]["compiled_code"] = 'select x as order_id from "db"."elsewhere"."t"'
    p = Project(manifest)
    entry = p.direct[f"model.{P}.fct_orders"]["order_id"]
    assert entry["kind"] == "unresolved" and "not in the project" in entry["note"]


def test_an_incremental_model_reading_itself_is_not_its_own_lineage(manifest):
    fct = f"model.{P}.fct_orders"
    manifest["nodes"][fct]["compiled_code"] = (
        f"select order_id, gross, country, one from {rel('intermediate', 'int_orders')} "
        f"where order_id not in (select loaded.order_id from {rel('marts', 'fct_orders')} as loaded)")
    p = Project(manifest)
    assert names(p.sources_of(fct, "order_id")) == ["shop.orders.id"] and p.unresolved_in_marts() == []


def test_dictionary_lists_every_mart_column_with_its_sources(manifest):
    text = Project(manifest).dictionary()
    assert "## fct_orders" in text and "| `gross` | text | derived | `shop.orders.amt`, `shop.orders.tax`; also the constant `0` | The gross. |" in text
    assert "| `one` | text | constant | the constant `1` | The one. |" in text
    assert "; also the constant `-1` |" in text  # the union branch that adds a fixed row is visible on order_id


def test_constants_show_their_value_and_generated_columns_do_not_pretend_to(manifest):
    fct = f"model.{P}.fct_orders"
    manifest["nodes"][fct]["compiled_code"] = (
        "select order_id, row_number() over (order by order_id) + 100 as gross, 'EE' as country, 1 as one "
        f"from {rel('intermediate', 'int_orders')}")
    p = Project(manifest)
    assert p.overall_kind(fct, "country") == "constant" and p.constants_of(fct, "country") == {"'EE'"}
    assert p.overall_kind(fct, "one") == "constant" and p.constants_of(fct, "one") == {"1"}
    assert p.overall_kind(fct, "gross") == "derived"  # it reads order_id through the window
    spine = "select cast('2020-01-01' as date) + n as order_id, 0 as gross, 'x' as country, 1 as one from (select 0 as n union all select 1) as g"
    manifest["nodes"][fct]["compiled_code"] = f"select order_id + 0 as order_id, gross, country, one from ({spine}) as s"
    p = Project(manifest)
    assert p.overall_kind(fct, "order_id") == "generated" and p.as_json()["fct_orders"]["columns"]["order_id"]["constants"] == []
    assert "generated; reads no source column" in p.dictionary()


def test_find_is_case_insensitive_and_explains_a_miss(manifest):
    p = Project(manifest)
    assert p.find("FCT_ORDERS.GROSS") == (f"model.{P}.fct_orders", "gross")
    with pytest.raises(SystemExit) as error:
        p.find("fct_orders.nope")
    assert "it has: order_id, gross, country, one" in str(error.value)
