{#
    Sales destinations, one row per destination code, with the surrogate key of
    the destination dimension and its unknown member. The key is defined here
    only: dim_destination selects it and int_report_revenue_by_destination
    joins to it.
#}

with

sales_destinations as (

    select * from {{ ref('seed_sales_destinations') }}

),

-- Two source spellings can share one destination code.
distinct_destinations as (

    select distinct
        destination_code,
        destination_name,
        destination_group,
        destination_type
    from sales_destinations

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key(['destination_code']) }} as destination_key,
        destination_code,
        destination_name,
        destination_group,
        destination_type
    from distinct_destinations

),

-- Revenue lines whose destination name is missing from the seed point to this row.
unknown_member as (

    select
        {{ unknown_member_key() }} as destination_key,
        'N/A' as destination_code,
        'Unknown destination' as destination_name,
        'Unknown' as destination_group,
        'Unknown' as destination_type

)

select * from keyed
union all
select * from unknown_member
