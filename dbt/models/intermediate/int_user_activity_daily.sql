{#- Grain: app x user x day the user was active (sent any event). Install attributes come from
    int_user_first_touch, so cohorts can be cut by the campaign and country users came from. -#}
with daily as (
    select
        app_id,
        user_pseudo_id,
        event_date as activity_date,
        arg_max(country_code, event_at) as country_code,
        arg_max(platform, event_at) as platform,
        arg_max(app_version, event_at) as app_version,
        count(*) filter (where event_name = 'session_start') as sessions,
        coalesce(sum(engagement_time_msec) filter (where event_name = 'user_engagement'), 0)
            / 1000.0 as engagement_sec,
        count(*) filter (where event_name = 'ad_impression') as ad_impressions,
        coalesce(sum(value_usd) filter (where event_name = 'ad_impression'), 0) as ad_revenue_usd,
        count(*) filter (where event_name = 'in_app_purchase') as purchases,
        coalesce(sum(value_usd) filter (where event_name = 'in_app_purchase'), 0) as iap_revenue_usd
    from {{ ref('stg_firebase__events') }}
    group by all
)

select
    d.*,
    d.ad_revenue_usd + d.iap_revenue_usd as revenue_usd,
    f.install_date,
    datediff('day', f.install_date, d.activity_date) as days_since_install,
    f.channel,
    f.campaign_id,
    f.country_code as install_country_code
from daily as d
inner join {{ ref('int_user_first_touch') }} as f
    on f.app_id = d.app_id and f.user_pseudo_id = d.user_pseudo_id
