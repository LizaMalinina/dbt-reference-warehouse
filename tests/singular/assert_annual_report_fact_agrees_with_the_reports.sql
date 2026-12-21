-- Conformance: every row of fct_annual_reports must carry the keys and
-- measures int_annual_reports has for that report today. This is what
-- catches an incremental load that keeps an old version of a report that was
-- corrected at the source. Returns the reports that differ.

with

reports as (

    select * from {{ ref('int_annual_reports') }}

),

loaded as (

    select * from {{ ref('fct_annual_reports') }}

)

select
    loaded.report_id,
    loaded.days_to_submit as loaded_days_to_submit,
    reports.days_to_submit as current_days_to_submit
from loaded
inner join reports
    on loaded.report_id = reports.report_id
where
    {{ dbt_utils.generate_surrogate_key([
        'loaded.company_key',
        'loaded.report_profile_key',
        'loaded.period_end_date_key',
        'loaded.submitted_date_key',
        'loaded.fiscal_year',
        'loaded.fiscal_period_days',
        'loaded.days_to_submit',
    ]) }} <> {{ dbt_utils.generate_surrogate_key([
        'reports.company_key',
        'reports.report_profile_key',
        'reports.period_end_date_key',
        'reports.submitted_date_key',
        'reports.fiscal_year',
        'reports.fiscal_period_days',
        'reports.days_to_submit',
    ]) }}
