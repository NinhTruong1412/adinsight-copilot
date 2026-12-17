{#- Grain: install day x app x channel x campaign x country x day N (0..cohort_max_day), for
    installs inside the data window. A row exists only once day N has been observed (install_date + N <= as_of - 1), so summing
    a day-N column always covers mature cohorts only. Revenue = Firebase ad revenue + IAP. -#}
with cohorts as (
    select install_date, app_id, channel, campaign_id, country_code, count(*) as cohort_users
    from {{ ref('int_user_first_touch') }}
    where installed_in_window
    group by all
),

cost as (
    select spend_date as install_date, app_id, campaign_id, country_code, sum(cost_usd) as cost_usd
    from {{ ref('fct_ua_spend_daily') }}
    group by all
),

activity as (
    select
        install_date,
        app_id,
        campaign_id,
        install_country_code as country_code,
        days_since_install as day_n,
        count(*) as retained_users,
        sum(revenue_usd) as revenue_usd
    from {{ ref('int_user_activity_daily') }}
    where days_since_install between 0 and {{ var('cohort_max_day') }}
    group by all
),

grid as (
    select c.*, d.day_n
    from cohorts as c
    cross join (select unnest(range(0, {{ var('cohort_max_day') }} + 1))::integer as day_n) as d
    where c.install_date + d.day_n <= date '{{ var("as_of") }}' - 1
)

select
    g.install_date,
    g.app_id,
    g.channel,
    g.campaign_id,
    g.country_code,
    g.day_n,
    g.cohort_users,
    coalesce(k.cost_usd, 0) as cohort_cost_usd,
    coalesce(a.retained_users, 0) as retained_users,
    coalesce(a.revenue_usd, 0) as revenue_usd,
    sum(coalesce(a.revenue_usd, 0)) over (
        partition by g.install_date, g.app_id, g.campaign_id, g.country_code
        order by g.day_n
    ) as cum_revenue_usd
from grid as g
left join activity as a
    on a.install_date = g.install_date
    and a.app_id = g.app_id
    and a.campaign_id = g.campaign_id
    and a.country_code = g.country_code
    and a.day_n = g.day_n
left join cost as k
    on k.install_date = g.install_date
    and k.app_id = g.app_id
    and k.campaign_id = g.campaign_id
    and k.country_code = g.country_code
