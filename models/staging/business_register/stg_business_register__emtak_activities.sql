with

source as (

    select * from {{ source('business_register', 'emtak_activities') }}

),

renamed as (

    select
        emtak_version as classification_version,
        emtak as activity_code,
        emtak_tekstina as activity_name_et
    from source

)

select * from renamed
