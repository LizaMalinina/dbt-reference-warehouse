with

activities as (

    select * from {{ ref('int_activities') }}

)

select
    activity_key,
    classification_version,
    activity_code,
    activity_name_et,
    division_code,
    section_code,
    section_name
from activities
