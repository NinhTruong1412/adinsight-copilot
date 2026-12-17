{#- Grain: day x app x platform x country (where users were that day). Firebase view of the
    app: active users, sessions, impressions and revenue measured on the device. -#}
select
    activity_date,
    app_id,
    platform,
    country_code,
    count(*) as dau,
    count(*) filter (where days_since_install = 0) as new_users,
    sum(sessions) as sessions,
    sum(engagement_sec) as engagement_sec,
    sum(ad_impressions) as ad_impressions,
    sum(ad_revenue_usd) as ad_revenue_usd,
    sum(purchases) as purchases,
    count(*) filter (where purchases > 0) as purchasers,
    sum(iap_revenue_usd) as iap_revenue_usd,
    sum(revenue_usd) as revenue_usd
from {{ ref('int_user_activity_daily') }}
group by all
