select
    app_id,
    app_name,
    genre,
    bundle_id,
    admob_app_id,
    aliases
from {{ source('ref', 'apps') }}
