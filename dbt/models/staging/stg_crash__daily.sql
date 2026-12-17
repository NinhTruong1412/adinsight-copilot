select
    "date" as crash_date,
    app_id,
    app_version,
    users,
    crash_free_users_rate
from {{ source('crash', 'crash_daily') }}
