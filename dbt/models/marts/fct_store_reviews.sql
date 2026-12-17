select review_id, app_id, app_version, review_date, rating, review_text, source_dataset
from {{ ref('stg_play__reviews') }}
