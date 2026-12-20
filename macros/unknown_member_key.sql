{#
    Surrogate key of the "unknown" row that every dimension carries. A fact row
    whose dimension member is missing (a late-arriving company, an activity code
    that is not in the classification yet) points to this row instead of being
    dropped by an inner join.
#}
{% macro unknown_member_key() -%}
    {{ dbt_utils.generate_surrogate_key(["'unknown'"]) }}
{%- endmacro %}
