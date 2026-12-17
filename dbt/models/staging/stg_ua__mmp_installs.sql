select
    m.appsflyer_id,
    a.app_id,
    m.platform,
    m.install_time as install_at,
    (m.install_time at time zone 'UTC')::date as install_date,
    m.country_code,
    m.media_source,
    m.campaign as campaign_id,
    m.cost_value as cost_usd,
    m.customer_user_id as user_pseudo_id,
    m._loaded_at as loaded_at
from {{ source('ua', 'mmp_installs') }} as m
inner join {{ ref('stg_ref__apps') }} as a on a.bundle_id = m.app_id
