{#
    Turns the snapshot's versions into dimension rows: English labels,
    validity intervals without gaps (from inclusive, to exclusive) and a
    surrogate key per version.
#}

with

company_states as (

    select * from {{ ref('stg_business_register__company_states') }}

),

legal_forms as (

    select * from {{ ref('seed_legal_forms') }}

),

company_statuses as (

    select * from {{ ref('seed_company_statuses') }}

),

size_categories as (

    select * from {{ ref('seed_size_categories') }}

),

labelled as (

    select
        company_states.registry_code,
        company_states.company_name,
        company_states.legal_form_code,
        company_states.status_code,
        company_states.first_registered_on,
        company_states.observed_from,
        company_states.observed_to,
        coalesce(legal_forms.legal_form_name, company_states.legal_form_name_et) as legal_form_name,
        coalesce(company_statuses.status_name, company_states.status_name_et) as status_name,
        -- The source spells the capital both ways.
        case
            when company_states.municipality_name = 'Tallinna linn' then 'Tallinn'
            else coalesce(company_states.municipality_name, 'Unknown')
        end as municipality_name,
        coalesce(replace(company_states.county_name, ' maakond', ' county'), 'Unknown') as county_name,
        coalesce(size_categories.size_category_name, 'Not reported') as size_category_name
    from company_states
    left join legal_forms
        on company_states.legal_form_code = legal_forms.legal_form_code
    left join company_statuses
        on company_states.status_code = company_statuses.status_code
    left join size_categories
        on company_states.size_category_name_et = size_categories.size_category_name_et

),

-- Cleaning can make two consecutive snapshot versions identical (the capital
-- is spelled two ways in the source). Keep a version only when a tracked
-- attribute differs from the version before it.
compared as (

    select
        *,
        {{ dbt_utils.generate_surrogate_key([
            'company_name', 'legal_form_code', 'status_code',
            'municipality_name', 'county_name', 'size_category_name'
        ]) }} as attribute_hash
    from labelled

),

with_previous as (

    select
        *,
        lag(attribute_hash) over (
            partition by registry_code
            order by observed_from
        ) as previous_attribute_hash
    from compared

),

changed as (

    select *
    from with_previous
    where
        previous_attribute_hash is null
        or previous_attribute_hash <> attribute_hash

),

sequenced as (

    select
        *,
        cast(
            row_number() over (
                partition by registry_code
                order by observed_from
            ) as {{ dbt.type_int() }}
        ) as version_number,
        lead(observed_from) over (
            partition by registry_code
            order by observed_from
        ) as next_observed_from
    from changed

),

bounded as (

    select
        registry_code,
        company_name,
        legal_form_code,
        legal_form_name,
        status_code,
        status_name,
        municipality_name,
        county_name,
        size_category_name,
        first_registered_on,
        version_number,
        -- The first version also covers the time before the first delivery.
        case
            when version_number = 1 then cast('{{ var("open_start_date") }}' as date)
            else observed_from
        end as valid_from,
        coalesce(next_observed_from, cast('{{ var("open_end_date") }}' as date)) as valid_to,
        {{ to_boolean('next_observed_from is null') }} as is_current
    from sequenced

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key(['registry_code', 'valid_from']) }} as company_key,
        registry_code,
        company_name,
        legal_form_code,
        legal_form_name,
        status_code,
        status_name,
        municipality_name,
        county_name,
        size_category_name,
        first_registered_on,
        version_number,
        valid_from,
        valid_to,
        is_current
    from bounded

),

-- Facts whose company is not (yet) in the register extract point to this row.
unknown_member as (

    select
        {{ unknown_member_key() }} as company_key,
        '-1' as registry_code,
        'Unknown company' as company_name,
        'N/A' as legal_form_code,
        'Unknown' as legal_form_name,
        'N/A' as status_code,
        'Unknown' as status_name,
        'Unknown' as municipality_name,
        'Unknown' as county_name,
        'Not reported' as size_category_name,
        cast(null as date) as first_registered_on,
        cast(1 as {{ dbt.type_int() }}) as version_number,
        cast('{{ var("open_start_date") }}' as date) as valid_from,
        cast('{{ var("open_end_date") }}' as date) as valid_to,
        {{ to_boolean('1 = 1') }} as is_current

)

select * from keyed
union all
select * from unknown_member
