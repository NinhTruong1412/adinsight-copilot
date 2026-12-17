select review_id, app_id, app_version, review_date, rating, text as review_text, source_app, source_dataset
from {{ source('play', 'reviews') }}
