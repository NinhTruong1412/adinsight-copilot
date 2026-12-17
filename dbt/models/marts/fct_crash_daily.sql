select
    crash_date,
    app_id,
    app_version,
    users,
    crash_free_users_rate,
    users * crash_free_users_rate as crash_free_users
from {{ ref('stg_crash__daily') }}
