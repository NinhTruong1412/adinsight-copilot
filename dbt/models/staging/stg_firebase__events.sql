{#-
  One row per event with the parameters the copilot needs unnested. Written against the GA4
  export schema (event_params as key/value structs, geo.country as a country name), so the same
  model reads the real export. App and country are mapped through the reference lists.
-#}
select
    strptime(e.event_date, '%Y%m%d')::date as event_date,
    make_timestamp(e.event_timestamp) as event_at,
    e.event_name,
    e.user_pseudo_id,
    make_timestamp(e.user_first_touch_timestamp) as first_touch_at,
    lower(e.platform) as platform,
    a.app_id,
    e.app_info.version as app_version,
    c.country_code,
    e.traffic_source.name as campaign_id,
    e.traffic_source.medium as traffic_medium,
    e.traffic_source.source as media_source,
    {{ event_param('ga_session_id', 'int') }} as ga_session_id,
    {{ event_param('ga_session_number', 'int') }} as ga_session_number,
    {{ event_param('engagement_time_msec', 'int') }} as engagement_time_msec,
    {{ event_param('ad_platform', 'string') }} as ad_platform,
    {{ event_param('ad_source', 'string') }} as ad_source_name,
    lower(replace({{ event_param('ad_format', 'string') }}, ' ', '_')) as ad_format,
    {{ event_param('ad_unit_name', 'string') }} as ad_unit_name,
    {{ event_param('value', 'number') }} as value_usd,
    {{ event_param('currency', 'string') }} as currency,
    {{ event_param('product_id', 'string') }} as product_id,
    {{ event_param('previous_app_version', 'string') }} as previous_app_version
from {{ source('firebase', 'events') }} as e
left join {{ ref('stg_ref__apps') }} as a on a.bundle_id = e.app_info.id
left join {{ ref('stg_ref__countries') }} as c on c.country_name = e.geo.country
