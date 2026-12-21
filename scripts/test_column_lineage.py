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
    assert "generated; no column value is read" in p.dictionary()


def test_find_is_case_insensitive_and_explains_a_miss(manifest):
    p = Project(manifest)
    assert p.find("FCT_ORDERS.GROSS") == (f"model.{P}.fct_orders", "gross")
    with pytest.raises(SystemExit) as error:
        p.find("fct_orders.nope")
    assert "it has: order_id, gross, country, one" in str(error.value)


# ---- cases an independent review found wrong; each is pinned here

MART = f"model.{P}.fct_orders"
A = rel("raw", "orders")


def mart(manifest, sql, parents=("source.demo.shop.orders",)):
    """The project with its mart replaced by one query over the source."""
    manifest["nodes"][MART]["compiled_code"] = sql
    manifest["nodes"][MART]["depends_on"] = {"nodes": list(parents)}
    return Project(manifest)


def test_a_literal_stops_being_a_columns_value_once_the_column_is_computed(manifest):
    inner = f"select id, cust from {A} union all select -1, 'Unknown'"
    p = mart(manifest, f"select id as order_id, length(cust) as gross, cust as country, case when tax > 0 then 'pos' else 'neg' end as one "
                       f"from (select s.id, s.cust, o.tax from ({inner}) as s left join {A} as o on s.id = o.id) as x")
    assert p.constants_of(MART, "country") == {"'Unknown'"} and p.constants_of(MART, "order_id") == {"-1"}  # passed on unchanged
    assert p.constants_of(MART, "gross") == set()  # length('Unknown') is not the constant 'Unknown'
    assert p.constants_of(MART, "one") == set() and p.overall_kind(MART, "one") == "derived"  # literals inside a CASE are part of it


def test_only_literals_are_constants(manifest):
    p = mart(manifest, f"select count(*) as order_id, current_date as gross, cast(-1 as integer) as country, 'x' as one from {A}")
    assert [p.overall_kind(MART, c) for c in p.columns[MART]] == ["generated", "generated", "constant", "constant"]
    assert p.expressions_of(MART, "order_id") == {"COUNT(*)"} and p.constants_of(MART, "order_id") == set()
    p = mart(manifest, "select v.id as order_id, 1 as gross, 2 as country, 3 as one from (values (1), (2)) as v(id)", parents=())
    assert p.overall_kind(MART, "order_id") == "generated" and p.expressions_of(MART, "order_id") == {"a VALUES list"}
    p = mart(manifest, f"select {'1 + ' * 40}1 as order_id, 1 as gross, 2 as country, 3 as one from {A}")
    assert next(iter(p.expressions_of(MART, "order_id"))).endswith("…")  # cut off visibly, not silently


def test_two_output_columns_with_one_name_are_not_traced(manifest):
    p = mart(manifest, f"select a.id, b.id, a.tax from {A} as a join {A} as b on a.id = b.id")
    assert p.columns[MART] == ["id", "tax"] and p.direct[MART]["id"]["kind"] == "unresolved"
    assert "2 columns named id" in p.direct[MART]["id"]["note"] and p.unresolved_in_marts() == ["fct_orders.id"]


def test_a_column_read_only_from_the_models_own_table_is_not_a_constant(manifest):
    own = rel("marts", "fct_orders")
    p = mart(manifest, f"select s.id as order_id, t.gross, coalesce(t.country, s.cust) as country, 1 as one from {A} as s left join {own} as t on s.id = t.order_id")
    assert p.direct[MART]["gross"]["kind"] == "unresolved" and "own table" in p.direct[MART]["gross"]["note"]
    assert p.overall_kind(MART, "country") == "derived" and "loaded before" in p.direct[MART]["country"]["note"]


def test_relations_are_told_apart_by_database(manifest):
    other = dict(manifest["sources"]["source.demo.shop.orders"], name="orders_copy", database="db2")
    manifest["sources"]["source.demo.other.orders_copy"] = other
    p = mart(manifest, f'select id as order_id, amt as gross, cust as country, 1 as one from "db2"."raw"."orders"', parents=("source.demo.other.orders_copy",))
    assert names(p.sources_of(MART, "gross")) == ["other.orders_copy.amt"]
    p = mart(manifest, f"select id as order_id, amt as gross, cust as country, 1 as one from {A}")
    assert names(p.sources_of(MART, "gross")) == ["shop.orders.amt"]
    manifest["sources"]["source.demo.other.orders_copy"]["database"] = "db"  # now two nodes are the same table
    with pytest.raises(SystemExit, match="both the relation"):
        Project(manifest)


def test_snapshot_columns_come_from_the_snapshots_own_key_and_timestamp(manifest):
    snap = f"snapshot.{P}.snap_orders"
    manifest["nodes"][snap]["config"] = {"unique_key": "id", "updated_at": "loaded", "snapshot_meta_column_names": {"dbt_valid_from": "valid_from", "dbt_valid_to": None}, "hard_deletes": "new_record"}
    p = Project(manifest)
    assert p.direct[snap]["dbt_scd_id"]["from"] == [(snap, "id"), (snap, "loaded")]  # its own columns, whatever it selects from
    assert "valid_from" in p.columns[snap] and "dbt_valid_from" not in p.columns[snap] and "dbt_valid_to" in p.columns[snap]
    assert p.overall_kind(snap, "dbt_is_deleted") == "generated"
    manifest["nodes"][snap]["config"] = {"unique_key": "no_such_column", "updated_at": "loaded"}
    assert Project(manifest).direct[snap]["dbt_scd_id"]["kind"] == "unresolved"


def test_quoted_and_mixed_case_column_names_are_matched(manifest):
    p = mart(manifest, f'select a."id" as order_id, a.AMT as gross, a."cust" as country, 1 as one from {A} as a')
    assert names(p.sources_of(MART, "order_id")) == ["shop.orders.id"] and names(p.sources_of(MART, "gross")) == ["shop.orders.amt"]
    p = mart(manifest, f"select a.nope as order_id, 1 as gross, 2 as country, 3 as one from {A} as a")
    assert p.direct[MART]["order_id"]["kind"] == "unresolved"  # the source declares no such column


def test_a_mart_without_readable_columns_fails_the_check(manifest):
    manifest["nodes"][MART]["compiled_code"] = "select order_id from ("
    manifest["nodes"][MART]["columns"] = {}
    assert Project(manifest).unresolved_in_marts() == ["fct_orders.* (no columns could be read from the model)"]


def test_a_partly_compiled_manifest_is_noticed(manifest):
    manifest["nodes"][f"model.{P}.int_orders"]["compiled_code"] = None
    assert Project(manifest).uncompiled == ["int_orders"]


def test_an_ephemeral_model_is_followed_into_the_model_that_inlines_it(manifest):
    eph = f"model.{P}.int_orders"
    manifest["nodes"][eph]["config"] = {"materialized": "ephemeral"}
    inlined = manifest["nodes"][eph]["compiled_code"]
    p = mart(manifest, f"with __dbt__cte__int_orders as ({inlined}) select order_id, gross, country, one from __dbt__cte__int_orders", parents=(eph,))
    assert names(p.sources_of(MART, "gross")) == ["shop.orders.amt", "shop.orders.tax"] and p.unresolved_in_marts() == []


def test_seed_headers_ignore_a_byte_order_mark_and_use_the_configured_delimiter(manifest, tmp_path):
    (tmp_path / "seeds").mkdir()
    (tmp_path / "seeds" / "missing.csv").write_bytes("\ufeffcode;label\nEE;Estonia\n".encode("utf-8"))
    manifest["nodes"][f"seed.{P}.countries"]["config"] = {"delimiter": ";"}
    assert Project(manifest, root=tmp_path).columns[f"seed.{P}.countries"] == ["code", "label"]


def test_impact_lists_what_could_not_be_traced_apart(manifest):
    manifest["nodes"][MART]["compiled_code"] = "select order_id from ("
    p = Project(manifest)
    src = "source.demo.shop.orders"
    assert (MART, "gross") not in p.impact_of(src, "amt")  # nothing is claimed about it
    assert (MART, "gross") in p.untraced_below(src)  # but it is listed as possibly affected


def test_pipes_in_descriptions_do_not_break_the_table(manifest):
    manifest["nodes"][MART]["columns"]["one"]["description"] = "a | b and an escaped \\| pipe"
    assert "| a \\| b and an escaped \\| pipe |" in Project(manifest).dictionary()


def test_many_models_in_a_row_are_answered_quickly(manifest):
    import time

    previous = f"model.{P}.int_orders"
    for i in range(25):  # each model computes both columns from both columns of the one before
        uid, node_ = node("model", f"step_{i}", "intermediate",
                          f"select order_id, gross + one as gross, country, gross - one as one from {rel('intermediate', short_name(previous))}", [previous])
        manifest["nodes"][uid] = node_
        previous = uid
    manifest["nodes"][MART]["compiled_code"] = f"select order_id, gross, country, one from {rel('intermediate', short_name(previous))}"
    manifest["nodes"][MART]["depends_on"] = {"nodes": [previous]}
    started = time.perf_counter()
    p = Project(manifest)
    assert p.overall_kind(MART, "gross") == "derived" and p.dictionary()
    assert time.perf_counter() - started < 20


def short_name(uid):
    return uid.split(".", 2)[2]


# ---- columns that decide rows: joins, filters, grouping

def test_join_keys_are_reported_as_row_uses_not_as_lineage(manifest):
    p = Project(manifest)
    orders, stg, joined, countries = "source.demo.shop.orders", f"model.{P}.stg_shop__orders", f"model.{P}.int_orders", f"seed.{P}.countries"
    assert p.row_uses[joined] == {(stg, "customer_code", "join"), (countries, "code", "join")}
    assert p.row_uses[stg] == set() and p.row_uses_unknown == set()
    # the staging model renames cust to customer_code: the join downstream is a use of the source column
    assert p.used_for_rows(orders, "cust") == [(joined, "join", "stg_shop__orders.customer_code")]
    assert p.used_for_rows(countries, "code") == [(joined, "join", "countries.code")]
    assert p.used_for_rows(orders, "amt") == []
    assert (MART, "country") not in p.impact_of(orders, "cust")  # still not lineage


def test_row_uses_are_followed_through_ctes_subqueries_and_unions(manifest):
    b = rel("ref", "countries")
    p = mart(manifest, f"""
        with s as (select * from {A}),
        both as (select id as k, tax as v from s union all select cust, amt from s),
        flagged as (select k, v from both where v > 0)
        select max(f.k) as order_id, count(*) as gross, s.cust as country, 1 as one
        from flagged as f inner join s on f.k = s.id
        where exists (select 1 from {b} as c where c.code = s.cust)
        group by s.cust having max(s.loaded) is not null""", parents=("source.demo.shop.orders", f"seed.{P}.countries"))
    src, seed = "source.demo.shop.orders", f"seed.{P}.countries"
    assert p.row_uses[MART] == {
        (src, "tax", "filter"), (src, "amt", "filter"),  # v in the union is tax in one branch and amt in the other
        (src, "id", "join"), (src, "cust", "join"),  # k likewise; and s.id on the other side of the join
        (src, "cust", "filter"), (seed, "code", "filter"),  # the correlated EXISTS
        (src, "cust", "group by"), (src, "loaded", "filter")}
    assert [(short_name(m), c) for m, c, _via in p.used_for_rows(src, "loaded")] == [("fct_orders", "filter")]


def test_a_model_whose_sql_cannot_be_read_claims_no_row_uses(manifest):
    manifest["nodes"][f"model.{P}.int_orders"]["compiled_code"] = "select order_id from ("
    p = Project(manifest)
    joined = f"model.{P}.int_orders"
    assert joined not in p.row_uses and p.used_for_rows("source.demo.shop.orders", "cust") == []
    assert (MART, "gross") in p.untraced_below("source.demo.shop.orders")  # what is behind it is listed as untraced instead


def test_row_uses_are_part_of_the_json_output(manifest):
    out = Project(manifest).as_json()
    assert out["int_orders"]["row_uses"] == [{"column": "stg_shop__orders.customer_code", "clause": "join"}, {"column": "countries.code", "clause": "join"}]
    assert out["fct_orders"]["row_uses"] == []
