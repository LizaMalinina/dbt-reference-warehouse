{{
    config(
        materialized='incremental',
        unique_key='report_id',
        on_schema_change='fail'
    )
}}

with

annual_reports as (

    select * from {{ ref('int_annual_reports') }}

    {% if is_incremental() %}
        -- Load every report that is not in the table yet, whenever it was
        -- filed: a filing date is not a safe watermark, because a report can
        -- arrive with an earlier date than one already loaded. Reports that
        -- were loaded before their company was known are loaded again, so
        -- that they leave the unknown company once it arrives.
        where
            report_id not in (
                select loaded.report_id
                from {{ this }} as loaded
                where loaded.company_key <> {{ unknown_member_key() }}
            )
    {% endif %}

)

select
    report_id,
    company_key,
    report_profile_key,
    period_end_date_key,
    submitted_date_key,
    fiscal_year,
    fiscal_period_days,
    days_to_submit
from annual_reports
