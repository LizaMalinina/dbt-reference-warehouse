{#
    One row per annual report with the company version that was valid on the
    last day of the fiscal period, and the measures derived from its dates.
#}

with

annual_reports as (

    select * from {{ ref('stg_business_register__annual_reports') }}

),

company_versions as (

    select * from {{ ref('int_company_versions') }}

),

size_categories as (

    select * from {{ ref('seed_size_categories') }}

),

measured as (

    select
        report_id,
        registry_code,
        fiscal_year,
        period_started_on,
        period_ended_on,
        submitted_on,
        selected_size_category_name_et,
        case
            when {{ is_true('is_consolidated') }} then 'Consolidated'
            else 'Unconsolidated'
        end as consolidation_status,
        case
            when {{ is_true('is_audited') }} then 'Audited'
            else 'Not audited'
        end as audit_status,
        -- The datediff macro expands to one long line on DuckDB, hence the noqa.
        cast(
            {{ dbt.datediff('period_started_on', 'period_ended_on', 'day') }} + 1 -- noqa: LT05
            as {{ dbt.type_int() }}
        ) as fiscal_period_days,
        cast(
            {{ dbt.datediff('period_ended_on', 'submitted_on', 'day') }} -- noqa: LT05
            as {{ dbt.type_int() }}
        ) as days_to_submit
    from annual_reports

),

joined as (

    select
        measured.report_id,
        measured.registry_code,
        coalesce(company_versions.company_key, {{ unknown_member_key() }}) as company_key,
        measured.fiscal_year,
        measured.period_started_on,
        measured.period_ended_on,
        measured.submitted_on,
        measured.consolidation_status,
        measured.audit_status,
        measured.fiscal_period_days,
        measured.days_to_submit,
        coalesce(size_categories.size_category_name, 'Not reported') as reporting_size_category_name
    from measured
    -- Point-in-time join: valid_from is inclusive, valid_to exclusive. A report
    -- whose company has no version is kept and points to the unknown company.
    left join company_versions
        on
            measured.registry_code = company_versions.registry_code
            and measured.period_ended_on >= company_versions.valid_from
            and measured.period_ended_on < company_versions.valid_to
    left join size_categories
        on measured.selected_size_category_name_et = size_categories.size_category_name_et

),

keyed as (

    select
        report_id,
        registry_code,
        company_key,
        {{ dbt_utils.generate_surrogate_key([
            'consolidation_status', 'audit_status', 'reporting_size_category_name'
        ]) }} as report_profile_key,
        {{ date_key('period_ended_on') }} as period_end_date_key,
        {{ date_key('submitted_on') }} as submitted_date_key,
        fiscal_year,
        period_started_on,
        period_ended_on,
        submitted_on,
        consolidation_status,
        audit_status,
        reporting_size_category_name,
        fiscal_period_days,
        days_to_submit
    from joined

)

select * from keyed
