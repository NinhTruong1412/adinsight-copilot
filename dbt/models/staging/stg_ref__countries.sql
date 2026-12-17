select country_code, country_name, tier
from {{ source('ref', 'countries') }}
