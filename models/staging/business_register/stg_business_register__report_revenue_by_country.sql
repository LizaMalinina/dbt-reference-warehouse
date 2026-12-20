with

source as (

    select * from {{ source('business_register', 'report_revenue_by_country') }}

),

renamed as (

    select
        cast(report_id as {{ dbt.type_bigint() }}) as report_id,
        riigi_nimetus as destination_name_et,
        cast(myygitulu as {{ dbt.type_bigint() }}) as revenue_eur
    from source

)

select * from renamed
