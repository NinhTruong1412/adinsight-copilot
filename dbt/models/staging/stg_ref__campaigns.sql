select campaign_id, app_id, channel, media_source, targeting
from {{ source('ref', 'campaigns') }}
