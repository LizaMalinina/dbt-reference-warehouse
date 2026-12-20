-- Business rule: a report cannot be filed before its fiscal period ends, and
-- under the Estonian Accounting Act a fiscal year lasts at most 18 months.
-- Returns the reports that break either condition.

select
    report_id,
    fiscal_period_days,
    days_to_submit
from {{ ref('fct_annual_reports') }}
where
    days_to_submit < 0
    or fiscal_period_days < 1
    or fiscal_period_days > 550
