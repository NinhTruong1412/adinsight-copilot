{#- Grain: day x app x ad unit x ad source x mediation group x country. Requests are counted
    once per ad source that took part in the group, so sum requests from the network fact. -#}
select
    m.report_date,
    m.app_id,
    m.ad_unit_id,
    m.ad_unit_name,
    m.format,
    m.country_code,
    c.tier,
    m.ad_source_id,
    m.ad_source_name,
    m.mediation_group,
    m.ad_requests,
    m.matched_requests,
    m.impressions,
    m.clicks,
    m.earnings_usd as revenue_usd,
    m.is_estimated,
    m.snapshot
from {{ ref('stg_admob__mediation_report') }} as m
left join {{ ref('dim_country') }} as c on c.country_code = m.country_code
