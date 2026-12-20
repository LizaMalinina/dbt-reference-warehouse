with

source as (

    select * from {{ source('business_register', 'report_revenue_by_activity') }}

),

renamed as (

    select
        cast(report_id as {{ dbt.type_bigint() }}) as report_id,
        emtak_version as classification_version,
        emtak as activity_code,
        {{ to_boolean("pohitegevusala = 'jah'") }} as is_main_activity,
        cast(jaotatud_myygitulu as {{ dbt.type_bigint() }}) as revenue_eur
    from source

)

select * from renamed
