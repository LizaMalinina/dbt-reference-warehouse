{#
    Schema of a model.

    On the local DuckDB file and on the shared targets (prod, ci) the
    configured schema name is used as it is: staging, intermediate, marts.
    On any other target, which is a developer's own connection to a shared
    warehouse, the name is prefixed with the developer's target schema, as
    dbt does by default, so that two people do not overwrite each other's
    tables. Models without a configured schema go to the target schema.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- elif target.type == 'duckdb' or target.name in ('prod', 'ci') -%}
        {{ custom_schema_name | trim }}
    {%- else -%}
        {{ target.schema }}_{{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
