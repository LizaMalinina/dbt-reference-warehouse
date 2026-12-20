with

company_versions as (

    select * from {{ ref('int_company_versions') }}

)

select
    company_key,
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
from company_versions
