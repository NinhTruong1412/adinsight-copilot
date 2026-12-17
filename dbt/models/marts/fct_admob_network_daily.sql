{#- Grain: day x app x ad unit x country x platform x app version x SDK x serving restriction.
    AdMob is the source of truth for ad revenue. `is_estimated`: the day is not final yet
    (AdMob still revises it until D+3), so the copilot must say the number may change. -#}
select
    n.report_date,
    n.app_id,
    n.ad_unit_id,
    n.ad_unit_name,
    n.format,
    n.country_code,
    c.tier,
    n.platform,
    n.app_version,
    n.gma_sdk_version,
    n.serving_restriction,
    n.ad_requests,
    n.matched_requests,
    n.impressions,
    n.clicks,
    n.earnings_usd as revenue_usd,
    n.is_estimated,
    n.snapshot
from {{ ref('stg_admob__network_report') }} as n
left join {{ ref('dim_country') }} as c on c.country_code = n.country_code
