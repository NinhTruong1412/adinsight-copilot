{#- Grain: day x app x channel x campaign x country. Installs from the MMP (organic included);
    cost from the Google Ads report for Google campaigns, from the MMP cost field otherwise. -#}
with installs as (
    select
        install_date as spend_date,
        app_id,
        campaign_id,
        country_code,
        count(*) as installs,
        sum(cost_usd) as mmp_cost_usd
    from {{ ref('stg_ua__mmp_installs') }}
    group by all
),

google as (
    select
        spend_date,
        app_id,
        campaign_id,
        country_code,
        sum(cost_usd) as google_cost_usd,
        sum(clicks) as clicks,
        sum(impressions) as impressions
    from {{ ref('stg_ua__google_ads_spend') }}
    group by all
)

select
    coalesce(i.spend_date, g.spend_date) as spend_date,
    coalesce(i.app_id, g.app_id) as app_id,
    c.channel,
    c.media_source,
    coalesce(i.campaign_id, g.campaign_id) as campaign_id,
    coalesce(i.country_code, g.country_code) as country_code,
    coalesce(i.installs, 0) as installs,
    case when c.is_paid then coalesce(i.installs, 0) else 0 end as paid_installs,
    case
        when c.channel = 'google_ads' then coalesce(g.google_cost_usd, 0)
        else coalesce(i.mmp_cost_usd, 0)
    end as cost_usd,
    case
        when c.channel = 'google_ads' then 'google_ads_report'
        when c.is_paid then 'mmp'
        else 'none'
    end as cost_source,
    g.clicks as ad_clicks,
    g.impressions as ad_impressions
from installs as i
full outer join google as g
    on g.spend_date = i.spend_date
    and g.campaign_id = i.campaign_id
    and g.country_code = i.country_code
inner join {{ ref('dim_campaign') }} as c on c.campaign_id = coalesce(i.campaign_id, g.campaign_id)
