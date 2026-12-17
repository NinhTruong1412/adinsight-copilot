select ad_unit_id, ad_unit_name, app_id, format
from {{ source('ref', 'ad_units') }}
