select event_date, country_code, event_name, event_type
from {{ source('ref', 'calendar_events') }}
