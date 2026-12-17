select
    g.segments_date::date as spend_date,
    c.app_id,
    g.campaign_name as campaign_id,
    g.campaign_id as google_campaign_id,
    g.geo_target_country as country_code,
    g.metrics_cost_micros as cost_micros,
    {{ micros_to_usd('g.metrics_cost_micros') }} as cost_usd,
    g.metrics_impressions as impressions,
    g.metrics_clicks as clicks,
    g.metrics_conversions as conversions,
    g._loaded_at as loaded_at
from {{ source('ua', 'google_ads_spend') }} as g
inner join {{ ref('stg_ref__campaigns') }} as c on c.campaign_id = g.campaign_name
