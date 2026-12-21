{#
    The landing table keeps every delivery. A snapshot records the state of
    its source at the moment it runs, so it reads one delivery: the one named
    by the variable snapshot_as_of (yyyy-mm-dd), or the latest when it is not
    set. run.py replays the deliveries in date order and names each one.
#}
{% snapshot snap_business_register__company_states %}

    select *
    from {{ source('business_register', 'company_states') }}
    where
        {% if var('snapshot_as_of', none) %}
            as_of_date = '{{ var("snapshot_as_of") }}'
        {% else %}
            as_of_date = (
                select max(deliveries.as_of_date)
                from {{ source('business_register', 'company_states') }} as deliveries
            )
        {% endif %}

{% endsnapshot %}
