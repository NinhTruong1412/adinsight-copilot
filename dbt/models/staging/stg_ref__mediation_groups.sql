select mediation_group, app_id, format, tier
from {{ source('ref', 'mediation_groups') }}
