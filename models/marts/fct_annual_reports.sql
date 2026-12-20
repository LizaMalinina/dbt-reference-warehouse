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
        -- Reports are filed once and never changed, and filing dates only move
        -- forward, so the latest filing date already loaded is the watermark.
        -- The day itself is reloaded; unique_key makes that idempotent.
        where
            submitted_date_key >= (
                select coalesce(max(loaded.submitted_date_key), 0)
                from {{ this }} as loaded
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
