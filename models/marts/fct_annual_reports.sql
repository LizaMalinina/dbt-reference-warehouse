with

annual_reports as (

    select * from {{ ref('int_annual_reports') }}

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
