-- Conformance: a report must point to the same company version in every fact.
-- The facts are loaded differently (one incrementally), so they can drift
-- apart when a company arrives late. Returns the rows that disagree.

with

reports as (

    select
        report_id,
        company_key
    from {{ ref('fct_annual_reports') }}

),

revenue_lines as (

    select
        report_id,
        company_key
    from {{ ref('fct_revenue_by_activity') }}
    union all
    select
        report_id,
        company_key
    from {{ ref('fct_revenue_by_destination') }}

)

select distinct
    revenue_lines.report_id,
    reports.company_key as report_company_key,
    revenue_lines.company_key as revenue_company_key
from revenue_lines
inner join reports
    on revenue_lines.report_id = reports.report_id
where revenue_lines.company_key <> reports.company_key
