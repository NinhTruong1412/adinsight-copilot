-- Revenue in fct_app_daily is exactly the revenue in int_user_activity_daily (no row lost or
-- duplicated by the aggregation).
with mart as (
    select sum(ad_revenue_usd) as ad, sum(iap_revenue_usd) as iap from {{ ref('fct_app_daily') }}
),

users as (
    select sum(ad_revenue_usd) as ad, sum(iap_revenue_usd) as iap
    from {{ ref('int_user_activity_daily') }}
)

select *
from mart cross join users
where abs(mart.ad - users.ad) > 1e-6 or abs(mart.iap - users.iap) > 1e-6
