select app_id, version as app_version, release_date, gma_sdk_version, is_hotfix, release_notes
from {{ source('ops', 'app_releases') }}
