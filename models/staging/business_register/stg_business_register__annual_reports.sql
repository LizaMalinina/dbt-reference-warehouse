with

source as (

    select * from {{ source('business_register', 'annual_reports') }}

),

renamed as (

    select
        cast(report_id as {{ dbt.type_bigint() }}) as report_id,
        registrikood as registry_code,
        oiguslik_vorm as legal_form_code,
        cast(aruandeaasta as {{ dbt.type_int() }}) as fiscal_year,
        {{ parse_dmy_date('period_start') }} as period_started_on,
        {{ parse_dmy_date('period_end') }} as period_ended_on,
        {{ parse_dmy_date('esitatud_kpv') }} as submitted_on,
        {{ to_boolean("kas_konsolideeritud = 'Jah'") }} as is_consolidated,
        {{ to_boolean("kas_auditeeritud = 'Jah'") }} as is_audited,
        valitud_aruanne_kategooria as selected_size_category_name_et,
        minimaalne_kategooria_andmete_alusel as minimum_size_category_name_et
    from source

)

select * from renamed
