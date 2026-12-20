-- Completeness: every staged annual report must be in fct_annual_reports and
-- the fact must hold nothing else. This is what catches an incremental load
-- that skips a late-filed report. Returns the report ids on one side only.

with

staged as (

    select report_id
    from {{ ref('stg_business_register__annual_reports') }}

),

loaded as (

    select report_id
    from {{ ref('fct_annual_reports') }}

)

select
    coalesce(staged.report_id, loaded.report_id) as report_id,
    case when loaded.report_id is null then 'missing from fact' else 'not in staging' end as problem
from staged
full outer join loaded
    on staged.report_id = loaded.report_id
where
    staged.report_id is null
    or loaded.report_id is null
