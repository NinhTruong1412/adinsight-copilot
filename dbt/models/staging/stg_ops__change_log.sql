select
    change_id,
    changed_at,
    (changed_at at time zone 'UTC')::date as change_date,
    app_id,
    change_type,
    entity,
    old_value,
    new_value,
    author,
    description
from {{ source('ops', 'change_log') }}
