select country_code, country_name, tier
from {{ ref('stg_ref__countries') }}
