with

annual_reports as (

    select * from {{ ref('int_annual_reports') }}

)

select distinct
    report_profile_key,
    consolidation_status,
    audit_status,
    reporting_size_category_name
from annual_reports
