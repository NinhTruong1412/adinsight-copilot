{#- Grain: app x day. AdMob earnings against the sum of Firebase ad_impression.value; they
    differ by a little in real life too (estimates, currency rounding, late events). -#}
with admob as (
    select
        report_date,
        app_id,
        sum(earnings_usd) as admob_earnings_usd,
        bool_or(is_estimated) as is_estimated
    from {{ ref('stg_admob__network_report') }}
    group by all
),

firebase as (
    select activity_date as report_date, app_id, sum(ad_revenue_usd) as firebase_ad_revenue_usd
    from {{ ref('int_user_activity_daily') }}
    group by all
)

select
    coalesce(a.report_date, f.report_date) as report_date,
    coalesce(a.app_id, f.app_id) as app_id,
    a.admob_earnings_usd,
    f.firebase_ad_revenue_usd,
    a.admob_earnings_usd / nullif(f.firebase_ad_revenue_usd, 0) - 1 as gap_pct,
    coalesce(a.is_estimated, false) as is_estimated
from admob as a
full outer join firebase as f on f.report_date = a.report_date and f.app_id = a.app_id
