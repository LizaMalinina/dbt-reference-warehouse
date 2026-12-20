-- Data quality signal, not a build failure. Where a report states revenue
-- both by activity and by destination, the two totals should be equal. The
-- published data does not always agree, so this test only warns and reports
-- how many reports differ by more than one euro.

{{ config(severity='warn') }}

with

by_activity as (

    select
        report_id,
        sum(revenue_eur) as revenue_eur
    from {{ ref('fct_revenue_by_activity') }}
    group by report_id

),

by_destination as (

    select
        report_id,
        sum(revenue_eur) as revenue_eur
    from {{ ref('fct_revenue_by_destination') }}
    group by report_id

)

select
    by_activity.report_id,
    by_activity.revenue_eur as activity_revenue_eur,
    by_destination.revenue_eur as destination_revenue_eur
from by_activity
inner join by_destination
    on by_activity.report_id = by_destination.report_id
where abs(by_activity.revenue_eur - by_destination.revenue_eur) > 1
