{#- Grain: event. Everything that changed (releases, mediation, floors, policy, campaigns,
    experiments) plus calendar events, so "what happened around day X" is one query. -#}
select
    change_id as event_id,
    changed_at as event_at,
    change_date as event_date,
    app_id,
    null::varchar as country_code,
    change_type as event_type,
    entity,
    old_value,
    new_value,
    author,
    description,
    'change_log' as source
from {{ ref('stg_ops__change_log') }}

union all

select
    'CAL-' || strftime(event_date, '%Y%m%d') || '-' || coalesce(country_code, 'ALL') as event_id,
    event_date::timestamptz as event_at,
    event_date,
    null as app_id,
    country_code,
    event_type,
    event_name as entity,
    null as old_value,
    null as new_value,
    null as author,
    event_name || coalesce(' (' || country_code || ')', '') as description,
    'calendar' as source
from {{ ref('stg_ref__calendar_events') }}
