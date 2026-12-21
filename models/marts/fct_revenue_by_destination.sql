with

revenue_by_destination as (

    select * from {{ ref('int_report_revenue_by_destination') }}

)

select
    revenue_by_destination_key,
    report_id,
    company_key,
    destination_key,
    period_end_date_key,
    report_profile_key,
    fiscal_year,
    revenue_eur
from revenue_by_destination
