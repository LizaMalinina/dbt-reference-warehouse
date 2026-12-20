{# Revenue lines by activity with the keys of the report they belong to. #}

with

revenue_by_activity as (

    select * from {{ ref('stg_business_register__report_revenue_by_activity') }}

),

annual_reports as (

    select * from {{ ref('int_annual_reports') }}

),

joined as (

    select
        revenue_by_activity.report_id,
        annual_reports.company_key,
        annual_reports.period_end_date_key,
        revenue_by_activity.classification_version,
        revenue_by_activity.activity_code,
        case
            when {{ is_true('revenue_by_activity.is_main_activity') }} then 'Main activity'
            else 'Secondary activity'
        end as activity_role,
        revenue_by_activity.revenue_eur
    from revenue_by_activity
    inner join annual_reports
        on revenue_by_activity.report_id = annual_reports.report_id

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key([
            'report_id', 'classification_version', 'activity_code'
        ]) }} as revenue_by_activity_key,
        {{ dbt_utils.generate_surrogate_key(['classification_version', 'activity_code']) }}
            as activity_key,
        report_id,
        company_key,
        period_end_date_key,
        activity_role,
        revenue_eur
    from joined

)

select * from keyed
