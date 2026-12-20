{#
    Small cross-database helpers. Each has a default implementation that is
    run on DuckDB and a Fabric (T-SQL) implementation that has NOT been run.
#}

{# Parse a dd.mm.yyyy string, the date format used by the business register. #}
{% macro parse_dmy_date(column_name) -%}
    {{ return(adapter.dispatch('parse_dmy_date')(column_name)) }}
{%- endmacro %}

{% macro default__parse_dmy_date(column_name) -%}
    cast(strptime({{ column_name }}, '%d.%m.%Y') as date)
{%- endmacro %}

{% macro fabric__parse_dmy_date(column_name) -%}
    convert(date, {{ column_name }}, 104)
{%- endmacro %}


{# Turn a condition into a boolean column. T-SQL has no boolean type. #}
{% macro to_boolean(condition) -%}
    {{ return(adapter.dispatch('to_boolean')(condition)) }}
{%- endmacro %}

{% macro default__to_boolean(condition) -%}
    coalesce({{ condition }}, false)
{%- endmacro %}

{% macro fabric__to_boolean(condition) -%}
    cast(case when {{ condition }} then 1 else 0 end as bit)
{%- endmacro %}


{# Calendar quarter (1 to 4) of a date. #}
{% macro quarter_of_year(column_name) -%}
    {{ return(adapter.dispatch('quarter_of_year')(column_name)) }}
{%- endmacro %}

{% macro default__quarter_of_year(column_name) -%}
    cast(quarter({{ column_name }}) as integer)
{%- endmacro %}

{% macro fabric__quarter_of_year(column_name) -%}
    datepart(quarter, {{ column_name }})
{%- endmacro %}


{# Use a boolean column as a condition. T-SQL needs a comparison on a bit. #}
{% macro is_true(column_name) -%}
    {{ return(adapter.dispatch('is_true')(column_name)) }}
{%- endmacro %}

{% macro default__is_true(column_name) -%}
    {{ column_name }}
{%- endmacro %}

{% macro fabric__is_true(column_name) -%}
    {{ column_name }} = 1
{%- endmacro %}
