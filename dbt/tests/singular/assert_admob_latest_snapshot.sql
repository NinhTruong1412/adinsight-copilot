-- Every AdMob key in the warehouse carries the newest snapshot the source has for it, and no
-- key of the source is missing.
with source_latest as (
    select
        strptime("DATE", '%Y%m%d')::date as report_date,
        AD_UNIT as ad_unit_id,
        COUNTRY as country_code,
        lower(PLATFORM) as platform,
        APP_VERSION_NAME as app_version,
        GMA_SDK_VERSION as gma_sdk_version,
        SERVING_RESTRICTION as serving_restriction,
        max(_snapshot) as snapshot
    from {{ source('admob', 'network_report') }}
    group by all
)

select s.*, f.snapshot as warehouse_snapshot
from source_latest as s
left join {{ ref('fct_admob_network_daily') }} as f
    using (report_date, ad_unit_id, country_code, platform, app_version, gma_sdk_version,
        serving_restriction)
where f.snapshot is distinct from s.snapshot
