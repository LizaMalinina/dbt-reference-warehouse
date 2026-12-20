with

source as (

    select * from {{ ref('snap_business_register__company_states') }}

),

renamed as (

    select
        dbt_scd_id as company_state_id,
        ariregistri_kood as registry_code,
        nimi as company_name,
        oiguslik_vorm as legal_form_code,
        oiguslik_vorm_tekstina as legal_form_name_et,
        staatus as status_code,
        staatus_tekstina as status_name_et,
        {{ parse_dmy_date('esmaregistreerimise_kpv') }} as first_registered_on,
        municipality as municipality_name,
        county as county_name,
        size_category as size_category_name_et,
        cast(dbt_valid_from as date) as observed_from,
        cast(dbt_valid_to as date) as observed_to
    from source

)

select * from renamed
