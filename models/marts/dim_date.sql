with

days as (

    {{ dbt_utils.date_spine(
        datepart="day",
        start_date="cast('" ~ var('date_spine_start') ~ "' as date)",
        end_date="cast('" ~ var('date_spine_end') ~ "' as date)"
    ) }}

),

typed as (

    select cast(date_day as date) as date_day
    from days

)

select
    {{ date_key('date_day') }} as date_key,
    date_day,
    cast(year(date_day) as {{ dbt.type_int() }}) as year_number,
    {{ quarter_of_year('date_day') }} as quarter_number,
    cast(month(date_day) as {{ dbt.type_int() }}) as month_number,
    case month(date_day)
        when 1 then 'January'
        when 2 then 'February'
        when 3 then 'March'
        when 4 then 'April'
        when 5 then 'May'
        when 6 then 'June'
        when 7 then 'July'
        when 8 then 'August'
        when 9 then 'September'
        when 10 then 'October'
        when 11 then 'November'
        else 'December'
    end as month_name,
    cast(day(date_day) as {{ dbt.type_int() }}) as day_of_month,
    cast({{ dbt.date_trunc('month', 'date_day') }} as date) as first_day_of_month
from typed
