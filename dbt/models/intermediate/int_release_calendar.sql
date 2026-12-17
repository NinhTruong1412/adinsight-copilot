{#- Grain: app x version. Release date, SDK, the version it replaced, and how fast users moved
    to it (share of the app's DAU on this version 1, 3 and 7 days after release). -#}
with releases as (
    select
        *,
        lag(app_version) over (partition by app_id order by release_date) as previous_version,
        lag(gma_sdk_version) over (partition by app_id order by release_date) as previous_sdk,
        lead(release_date) over (partition by app_id order by release_date) as next_release_date
    from {{ ref('stg_ops__app_releases') }}
),

version_dau as (
    select app_id, activity_date, app_version, count(*) as dau
    from {{ ref('int_user_activity_daily') }}
    group by all
),

share as (
    select
        app_id,
        activity_date,
        app_version,
        dau / sum(dau) over (partition by app_id, activity_date) as dau_share
    from version_dau
)

select
    r.app_id,
    r.app_version,
    r.release_date,
    r.gma_sdk_version,
    r.previous_version,
    r.previous_sdk,
    coalesce(r.gma_sdk_version <> r.previous_sdk, false) as is_sdk_upgrade,
    r.is_hotfix,
    r.next_release_date,
    r.release_notes,
    max(s.dau_share) filter (where s.activity_date = r.release_date + 1) as adoption_d1,
    max(s.dau_share) filter (where s.activity_date = r.release_date + 3) as adoption_d3,
    max(s.dau_share) filter (where s.activity_date = r.release_date + 7) as adoption_d7
from releases as r
left join share as s on s.app_id = r.app_id and s.app_version = r.app_version
group by all
