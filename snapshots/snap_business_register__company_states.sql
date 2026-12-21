{#
    The landing table keeps every delivery. A snapshot records the state of
    its source at the moment it runs, so it reads the latest delivery only:
    run after each delivery, it writes a new version of every company whose
    checked columns changed.
#}
{% snapshot snap_business_register__company_states %}

    select *
    from {{ source('business_register', 'company_states') }}
    where
        as_of_date = (
            select max(deliveries.as_of_date)
            from {{ source('business_register', 'company_states') }} as deliveries
        )

{% endsnapshot %}
