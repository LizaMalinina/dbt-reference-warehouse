with

activities as (

    select * from {{ ref('stg_business_register__emtak_activities') }}

),

divisions as (

    select * from {{ ref('seed_nace_divisions') }}

),

with_division as (

    select
        classification_version,
        activity_code,
        activity_name_et,
        substring(activity_code, 1, 2) as division_code
    from activities

)

select
    {{ dbt_utils.generate_surrogate_key([
        'with_division.classification_version', 'with_division.activity_code'
    ]) }} as activity_key,
    with_division.classification_version,
    with_division.activity_code,
    with_division.activity_name_et,
    with_division.division_code,
    divisions.section_code,
    divisions.section_name
from with_division
left join divisions
    on
        with_division.classification_version = divisions.classification_version
        and with_division.division_code = divisions.division_code
union all
select
    {{ unknown_member_key() }} as activity_key,
    'N/A' as classification_version,
    'N/A' as activity_code,
    'Unknown activity' as activity_name_et,
    '00' as division_code,
    '?' as section_code,
    'Unknown' as section_name
