{#
    Revenue lines by destination, mapped to the destination list and summed to
    one row per report and destination. The source repeats a destination in
    some reports and spells one remainder group in two ways.
#}

with

revenue_by_country as (

    select * from {{ ref('stg_business_register__report_revenue_by_country') }}

),

sales_destinations as (

    select * from {{ ref('seed_sales_destinations') }}

),

destinations as (

    select * from {{ ref('int_destinations') }}

),

annual_reports as (

    select * from {{ ref('int_annual_reports') }}

),

mapped as (

    select
        revenue_by_country.report_id,
        -- a name that is missing from the seed is kept under the unknown destination
        coalesce(destinations.destination_key, {{ unknown_member_key() }}) as destination_key,
        revenue_by_country.revenue_eur
    from revenue_by_country
    left join sales_destinations
        on revenue_by_country.destination_name_et = sales_destinations.destination_name_et
    left join destinations
        on sales_destinations.destination_code = destinations.destination_code

),

summed as (

    select
        report_id,
        destination_key,
        cast(sum(revenue_eur) as {{ dbt.type_bigint() }}) as revenue_eur
    from mapped
    group by report_id, destination_key

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key(['summed.report_id', 'destinations.destination_code']) }}
            as revenue_by_destination_key,
        summed.destination_key,
        summed.report_id,
        annual_reports.company_key,
        annual_reports.period_end_date_key,
        annual_reports.report_profile_key,
        annual_reports.fiscal_year,
        summed.revenue_eur
    from summed
    inner join destinations
        on summed.destination_key = destinations.destination_key
    inner join annual_reports
        on summed.report_id = annual_reports.report_id

)

select * from keyed
