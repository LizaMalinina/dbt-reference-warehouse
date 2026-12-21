{#
    One row per calendar day. Kept as its own model so that the date spine's
    CTEs are not nested inside another CTE, which Fabric Warehouse does not
    support in model materialisations.

    The range comes from two variables in dbt_project.yml and does not follow
    the calendar: a build must not change because a year has ended.
#}

{{ dbt_utils.date_spine(
    datepart="day",
    start_date="cast('" ~ var('date_spine_start') ~ "' as date)",
    end_date="cast('" ~ var('date_spine_end') ~ "' as date)"
) }}
