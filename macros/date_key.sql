{# Integer yyyymmdd key of a date, the key of dim_date. #}
{% macro date_key(column_name) -%}
    cast(
        year({{ column_name }}) * 10000 + month({{ column_name }}) * 100 + day({{ column_name }})
        as {{ dbt.type_int() }}
    )
{%- endmacro %}
