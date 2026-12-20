-- Business rule: at any point in time a company has exactly one version.
-- Versions of a company must follow each other without gap or overlap, and
-- exactly one of them is current. Returns the companies that break this.

with

versions as (

    select
        registry_code,
        valid_from,
        valid_to,
        is_current,
        lead(valid_from) over (
            partition by registry_code
            order by valid_from
        ) as next_valid_from
    from {{ ref('dim_company') }}

),

per_company as (

    select
        registry_code,
        sum(case when {{ is_true('is_current') }} then 1 else 0 end) as current_versions,
        sum(
            case
                when valid_from >= valid_to then 1
                when next_valid_from is not null and next_valid_from <> valid_to then 1
                else 0
            end
        ) as broken_intervals
    from versions
    group by registry_code

)

select *
from per_company
where
    current_versions <> 1
    or broken_intervals > 0
