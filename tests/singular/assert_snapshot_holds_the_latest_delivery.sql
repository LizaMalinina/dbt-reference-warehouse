-- Completeness of the Type 2 history: the current version of every company in
-- the snapshot must be the state the latest landed delivery gives it. This is
-- what catches a delivery that was landed but never reached the snapshot.
-- Returns the companies of the latest delivery that have no matching current
-- version.

with

deliveries as (

    select * from {{ source('business_register', 'company_states') }}

),

latest_delivery as (

    select *
    from deliveries
    where as_of_date = (select max(every_delivery.as_of_date) from deliveries as every_delivery)

),

current_versions as (

    select *
    from {{ ref('snap_business_register__company_states') }}
    where dbt_valid_to is null

)

select
    latest_delivery.ariregistri_kood,
    latest_delivery.as_of_date
from latest_delivery
left join current_versions
    on
        latest_delivery.ariregistri_kood = current_versions.ariregistri_kood
        and {{ dbt_utils.generate_surrogate_key([
            'latest_delivery.nimi',
            'latest_delivery.oiguslik_vorm',
            'latest_delivery.staatus',
            'latest_delivery.municipality',
            'latest_delivery.county',
            'latest_delivery.size_category',
        ]) }} = {{ dbt_utils.generate_surrogate_key([
            'current_versions.nimi',
            'current_versions.oiguslik_vorm',
            'current_versions.staatus',
            'current_versions.municipality',
            'current_versions.county',
            'current_versions.size_category',
        ]) }}
where current_versions.ariregistri_kood is null
