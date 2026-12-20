{#
    Landing step for the local DuckDB target only: replace raw.<table_name>
    with the contents of a CSV file, every column as text.

    This stands in for whatever loads the landing zone on a real platform
    (a pipeline, COPY INTO, a replication tool). It is deliberately outside
    the dbt DAG: dbt transforms data, it does not ingest it.

    Usage:
        dbt run-operation load_raw_table \
            --args '{table_name: annual_reports, file_path: data/raw/annual_reports.csv}'
#}
{% macro load_raw_table(table_name, file_path) %}
    {% if target.type != 'duckdb' %}
        {{ exceptions.raise_compiler_error(
            "load_raw_table only supports the duckdb target. On other platforms, "
            ~ "load data/raw into the raw schema with the platform's own tooling."
        ) }}
    {% endif %}
    {% do run_query("create schema if not exists raw") %}
    {% set load_sql %}
        create or replace table raw.{{ table_name }} as
        select *
        from read_csv('{{ file_path }}', header = true, all_varchar = true)
    {% endset %}
    {% do run_query(load_sql) %}
    {% set row_count = run_query("select count(*) from raw." ~ table_name).columns[0][0] %}
    {{ log("loaded raw." ~ table_name ~ " from " ~ file_path ~ " (" ~ row_count ~ " rows)", info=true) }}
{% endmacro %}
