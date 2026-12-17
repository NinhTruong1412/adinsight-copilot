select campaign_id, app_id, channel, media_source, targeting, channel <> 'organic' as is_paid
from {{ ref('stg_ref__campaigns') }}
