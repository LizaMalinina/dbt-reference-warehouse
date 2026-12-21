-- Data quality signal, not a build failure.
-- A revenue line points to the unknown activity when its activity code is
-- missing from the classification. Such rows are kept on purpose; this
-- test is what makes them visible. Returns those rows.

{{ config(severity='warn') }}

select *
from {{ ref('fct_revenue_by_activity') }}
where activity_key = {{ unknown_member_key() }}
