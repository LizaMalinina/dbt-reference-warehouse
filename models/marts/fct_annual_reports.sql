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

),

{% if is_incremental() %}

    loaded as (

        select * from {{ this }}

    ),

{% endif %}

to_load as (

    select
        annual_reports.report_id,
        annual_reports.company_key,
        annual_reports.report_profile_key,
        annual_reports.period_end_date_key,
        annual_reports.submitted_date_key,
        annual_reports.fiscal_year,
        annual_reports.fiscal_period_days,
        annual_reports.days_to_submit
    from annual_reports

    {% if is_incremental() %}
        -- Load every report that is not in the table yet, whenever it was
        -- filed: a filing date is not a safe watermark, because a report can
        -- arrive with an earlier date than one already loaded. A report that
        -- is in the table is loaded again when any of its keys or measures
        -- differs: a corrected report, or one loaded before its company was
        -- known, which then leaves the unknown company. The two sides are
        -- compared as one hash, so that a change to or from NULL counts.
        left join loaded
            on annual_reports.report_id = loaded.report_id
        where
            loaded.report_id is null
            or {{ dbt_utils.generate_surrogate_key([
                'annual_reports.company_key',
                'annual_reports.report_profile_key',
                'annual_reports.period_end_date_key',
                'annual_reports.submitted_date_key',
                'annual_reports.fiscal_year',
                'annual_reports.fiscal_period_days',
                'annual_reports.days_to_submit',
            ]) }} <> {{ dbt_utils.generate_surrogate_key([
                'loaded.company_key',
                'loaded.report_profile_key',
                'loaded.period_end_date_key',
                'loaded.submitted_date_key',
                'loaded.fiscal_year',
                'loaded.fiscal_period_days',
                'loaded.days_to_submit',
            ]) }}
    {% endif %}

)

select * from to_load
