{#- Grain: app x user, for every user seen in the window. As in the GA4 export, every event
    carries user_first_touch_timestamp and the user's acquisition source, so users installed
    before the data starts (no first_open in the window) still get an install date and
    campaign. `installed_in_window`: the install itself is in the data (cohorts use only these).
    MMP cost per install where the network reports it (Google Ads cost is per campaign x day). -#}
with users as (
    select
        app_id,
        user_pseudo_id,
        min(first_touch_at) as install_at,
        arg_min(country_code, event_at) as country_code,
        arg_min(platform, event_at) as platform,
        arg_min(campaign_id, event_at) as campaign_id,
        arg_min(media_source, event_at) as media_source,
        arg_min(app_version, event_at) filter (where event_name = 'first_open')
            as install_app_version,
        bool_or(event_name = 'first_open') as has_first_open
    from {{ ref('stg_firebase__events') }}
    group by all
),

window_start as (
    select min(event_date) as first_day from {{ ref('stg_firebase__export_log') }}
)

select
    u.app_id,
    u.user_pseudo_id,
    u.install_at,
    u.install_at::date as install_date,
    u.install_at::date >= w.first_day as installed_in_window,
    u.has_first_open,
    u.country_code,
    u.platform,
    u.campaign_id,
    u.media_source,
    c.channel,
    u.install_app_version,
    m.cost_usd as mmp_cost_usd
from users as u
cross join window_start as w
left join {{ ref('stg_ref__campaigns') }} as c on c.campaign_id = u.campaign_id
left join {{ ref('stg_ua__mmp_installs') }} as m
    on m.app_id = u.app_id and m.user_pseudo_id = u.user_pseudo_id
