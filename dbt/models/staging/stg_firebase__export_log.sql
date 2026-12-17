select
    app_id,
    strptime(table_suffix, '%Y%m%d')::date as event_date,
    loaded_at,
    rows as row_count
from {{ source('firebase', 'export_log') }}
