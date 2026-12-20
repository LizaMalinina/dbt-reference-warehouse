{# Revenue lines by activity with the keys of the report they belong to. #}

with

revenue_by_activity as (

    select * from {{ ref('stg_business_register__report_revenue_by_activity') }}

),

annual_reports as (

    select * from {{ ref('int_annual_reports') }}

),

activities as (

    select * from {{ ref('stg_business_register__emtak_activities') }}

),

joined as (

    select
        revenue_by_activity.report_id,
        annual_reports.company_key,
        annual_reports.period_end_date_key,
        revenue_by_activity.classification_version,
        revenue_by_activity.activity_code,
        activities.activity_code as known_activity_code,
        case
            when {{ is_true('revenue_by_activity.is_main_activity') }} then 'Main activity'
            else 'Secondary activity'
        end as activity_role,
        revenue_by_activity.revenue_eur
    from revenue_by_activity
    inner join annual_reports
        on revenue_by_activity.report_id = annual_reports.report_id
    left join activities
        on
            revenue_by_activity.classification_version = activities.classification_version
            and revenue_by_activity.activity_code = activities.activity_code

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key([
            'report_id', 'classification_version', 'activity_code'
        ]) }} as revenue_by_activity_key,
        -- a code that is missing from the classification points to the unknown activity
        case
            when known_activity_code is null then {{ unknown_member_key() }}
            else {{ dbt_utils.generate_surrogate_key(['classification_version', 'activity_code']) }}
        end as activity_key,
        report_id,
        company_key,
        period_end_date_key,
        activity_role,
        revenue_eur
    from joined

)

select * from keyed
