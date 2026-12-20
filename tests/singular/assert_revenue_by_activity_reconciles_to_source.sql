-- Reconciliation: the fact must carry every revenue line of the staged
-- source, no more and no less. Compares revenue and row count per report and
-- returns the reports that differ, including reports missing on either side.

with

source_totals as (

    select
        report_id,
        sum(revenue_eur) as revenue_eur,
        count(*) as line_count
    from {{ ref('stg_business_register__report_revenue_by_activity') }}
    group by report_id

),

fact_totals as (

    select
        report_id,
        sum(revenue_eur) as revenue_eur,
        count(*) as line_count
    from {{ ref('fct_revenue_by_activity') }}
    group by report_id

)

select
    coalesce(source_totals.report_id, fact_totals.report_id) as report_id,
    source_totals.revenue_eur as source_revenue_eur,
    fact_totals.revenue_eur as fact_revenue_eur,
    source_totals.line_count as source_line_count,
    fact_totals.line_count as fact_line_count
from source_totals
full outer join fact_totals
    on source_totals.report_id = fact_totals.report_id
where
    source_totals.report_id is null
    or fact_totals.report_id is null
    or source_totals.revenue_eur <> fact_totals.revenue_eur
    or source_totals.line_count <> fact_totals.line_count
