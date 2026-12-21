with

destinations as (

    select * from {{ ref('int_destinations') }}

)

select
    destination_key,
    destination_code,
    destination_name,
    destination_group,
    destination_type
from destinations
