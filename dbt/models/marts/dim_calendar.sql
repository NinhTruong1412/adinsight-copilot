{#- Grain: day, over the data window. Holidays and budget events are listed per day so the
    copilot can tell seasonality from incidents. -#}
with days as (
    select unnest(generate_series(
        (select min(report_date) from {{ ref('stg_admob__network_report') }}),
        date '{{ var("as_of") }}',
        interval 1 day
    ))::date as date_day
),

events as (
    select
        event_date,
        string_agg(coalesce(country_code || ': ', '') || event_name, '; ' order by country_code)
            as events,
        list(distinct event_type order by event_type) as event_types
    from {{ ref('stg_ref__calendar_events') }}
    group by 1
)

select
    d.date_day,
    isodow(d.date_day) as iso_day_of_week,
    dayname(d.date_day) as day_name,
    isodow(d.date_day) >= 6 as is_weekend,
    date_trunc('week', d.date_day)::date as week_start,
    date_trunc('month', d.date_day)::date as month_start,
    day(d.date_day) as day_of_month,
    datediff('day', d.date_day, last_day(d.date_day)) as days_to_month_end,
    e.events,
    coalesce(e.event_types, []) as event_types,
    e.events is not null as has_event,
    d.date_day >= date '{{ var("as_of") }}' as is_after_as_of
from days as d
left join events as e on e.event_date = d.date_day
