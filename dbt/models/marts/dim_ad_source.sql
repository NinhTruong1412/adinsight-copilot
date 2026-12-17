select ad_source_id, ad_source_name
from {{ ref('stg_ref__ad_sources') }}
