-- Data quality signal, not a build failure.
-- An annual report points to the unknown company when no company version
-- covers the last day of its fiscal period. Such rows are kept on purpose; this
-- test is what makes them visible. Returns those rows.

{{ config(severity='warn') }}

select *
from {{ ref('fct_annual_reports') }}
where company_key = {{ unknown_member_key() }}
