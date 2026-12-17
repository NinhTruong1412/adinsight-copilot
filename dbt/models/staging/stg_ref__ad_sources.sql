select ad_source_id, ad_source_name
from {{ source('ref', 'ad_sources') }}
