-- Reconciliation: the fact must carry all staged revenue by destination.
-- Lines are summed per report and destination on the way, so revenue is
-- compared per report, not line counts. Returns the reports that differ,
-- including reports missing on either side.

with

source_totals as (

    select
        report_id,
        sum(revenue_eur) as revenue_eur
    from {{ ref('stg_business_register__report_revenue_by_country') }}
    group by report_id

),

fact_totals as (

    select
        report_id,
        sum(revenue_eur) as revenue_eur
    from {{ ref('fct_revenue_by_destination') }}
    group by report_id

)

select
    coalesce(source_totals.report_id, fact_totals.report_id) as report_id,
    source_totals.revenue_eur as source_revenue_eur,
    fact_totals.revenue_eur as fact_revenue_eur
from source_totals
full outer join fact_totals
    on source_totals.report_id = fact_totals.report_id
where
    source_totals.report_id is null
    or fact_totals.report_id is null
    or source_totals.revenue_eur <> fact_totals.revenue_eur
