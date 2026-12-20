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

)

select
    {{ dbt_utils.generate_surrogate_key(['destination_code']) }} as destination_key,
    destination_code,
    destination_name,
    destination_group,
    destination_type
from distinct_destinations
