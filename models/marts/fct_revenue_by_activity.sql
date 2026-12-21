with

revenue_by_activity as (

    select * from {{ ref('int_report_revenue_by_activity') }}

)

select
    revenue_by_activity_key,
    report_id,
    company_key,
    activity_key,
    period_end_date_key,
    report_profile_key,
    fiscal_year,
    activity_role,
    revenue_eur
from revenue_by_activity
