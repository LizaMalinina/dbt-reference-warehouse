{#
    Landing step for the local DuckDB target only. It stands in for whatever
    loads the landing zone on a real platform (a pipeline, COPY INTO, a
    replication tool) and is deliberately outside the dbt DAG: dbt transforms
    data, it does not ingest it.

    Every delivered column is landed as text. Two columns are added to each
    row: _loaded_at (when the row was landed, in UTC) and _source_file (the
    file it came from).

    load_raw_tables   replaces each table with the contents of its file
    append_delivery   adds one delivery to a table that keeps every delivery;
                      a file that was landed before is not landed again

    Usage:
        dbt run-operation load_raw_tables --args '{tables: {annual_reports: data/raw/annual_reports.csv}}'
        dbt run-operation append_delivery \
            --args '{table_name: company_states, file_path: data/raw/company_states/company_states_2019-12-31.csv}'
#}
{% macro _require_duckdb(macro_name) %}
    {% if target.type != 'duckdb' %}
        {{ exceptions.raise_compiler_error(
            macro_name ~ " only supports the duckdb target. On other platforms, "
            ~ "load data/raw into the raw schema with the platform's own tooling."
        ) }}
    {% endif %}
    {% do run_query("create schema if not exists raw") %}
{% endmacro %}


{% macro _landed_rows(file_path) %}
    select
        *,
        cast(current_timestamp at time zone 'UTC' as timestamp) as _loaded_at,
        '{{ file_path.split("/") | last }}' as _source_file
    from read_csv('{{ file_path }}', header = true, all_varchar = true)
{% endmacro %}


{% macro load_raw_tables(tables) %}
    {{ _require_duckdb("load_raw_tables") }}
    {% for table_name, file_path in tables.items() %}
        {% do run_query("create or replace table raw." ~ table_name ~ " as " ~ _landed_rows(file_path)) %}
        {% set row_count = run_query("select count(*) from raw." ~ table_name).columns[0][0] %}
        {{ log("loaded raw." ~ table_name ~ " from " ~ file_path ~ " (" ~ row_count ~ " rows)", info=true) }}
    {% endfor %}
{% endmacro %}


{% macro append_delivery(table_name, file_path) %}
    {{ _require_duckdb("append_delivery") }}
    {% set source_file = file_path.split("/") | last %}
    {% do run_query("create table if not exists raw." ~ table_name ~ " as " ~ _landed_rows(file_path) ~ " limit 0") %}
    {% set landed_before = run_query(
        "select count(*) from raw." ~ table_name ~ " where _source_file = '" ~ source_file ~ "'"
    ).columns[0][0] %}
    {% if landed_before > 0 %}
        {{ log("raw." ~ table_name ~ " already holds " ~ source_file ~ " (" ~ landed_before ~ " rows): nothing landed", info=true) }}
    {% else %}
        {% do run_query("insert into raw." ~ table_name ~ " by name " ~ _landed_rows(file_path)) %}
        {% set row_count = run_query("select count(*) from raw." ~ table_name).columns[0][0] %}
        {{ log("appended " ~ source_file ~ " to raw." ~ table_name ~ " (" ~ row_count ~ " rows in all)", info=true) }}
    {% endif %}
{% endmacro %}
