{#
    One row per calendar day. Kept as its own model so that the date spine's
    CTEs are not nested inside another CTE, which Fabric Warehouse does not
    support in model materialisations.

    The spine ends two years after the current year unless date_spine_end is
    set, so that a filing date never falls outside dim_date as time passes.
#}

{% set spine_end = var('date_spine_end', none) or (modules.datetime.date.today().year + 2) ~ '-01-01' %}

{{ dbt_utils.date_spine(
    datepart="day",
    start_date="cast('" ~ var('date_spine_start') ~ "' as date)",
    end_date="cast('" ~ spine_end ~ "' as date)"
) }}
