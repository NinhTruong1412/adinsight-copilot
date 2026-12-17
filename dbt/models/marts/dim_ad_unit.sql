select u.ad_unit_id, u.ad_unit_name, u.app_id, a.app_name, u.format
from {{ ref('stg_ref__ad_units') }} as u
inner join {{ ref('stg_ref__apps') }} as a on a.app_id = u.app_id
